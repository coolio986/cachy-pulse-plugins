// CPU tuning page for Cachy Pulse. Talks to the cachy-cpu-tuning service, see PROTOCOL.md; never touches hardware.
#include "plugin-api.h"
#include "theme.h"
#include <QLocalSocket>
#include <QtWidgets>
#include <cmath>
#include <functional>

static const char program[] = "/usr/local/bin/cachy-cpu-tuning", unit[] = "/etc/systemd/system/cachy-cpu-tuning.service";
static const char connectAi[] = "claude mcp add --scope user cpu-tuning -- /usr/local/bin/cachy-cpu-tuning mcp";

static QString socketPath() {
    return qEnvironmentVariable("TUNING_SOCKET", "/run/cachy-cpu-tuning/socket");
}
static QLabel *named(const QString &text, const char *name = nullptr) {
    auto *l = new QLabel(text);
    if (name) l->setObjectName(name);
    return l;
}
// Text that may come from a profile, a note or the service. Never read as rich text.
static QLabel *plain(const char *name = nullptr) {
    auto *l = named("", name);
    l->setTextFormat(Qt::PlainText);
    l->setWordWrap(true);
    return l;
}
static QString colored(const QColor &c, const QString &html) {
    return QString("<span style='color:%1'>%2</span>").arg(ui::hex(c), html);
}
static void setColor(QWidget *w, const QColor &c) {
    const QString s = c.isValid() ? "color:" + ui::hex(c) : QString();
    if (w->styleSheet() != s) w->setStyleSheet(s);
}
static QString duration(int s) {
    if (s < 60) return QString("%1 s").arg(s);
    if (s < 3600) return s % 60 ? QString("%1 min %2 s").arg(s / 60).arg(s % 60) : QString("%1 min").arg(s / 60);
    return s % 3600 < 60 ? QString("%1 h").arg(s / 3600) : QString("%1 h %2 min").arg(s / 3600).arg(s / 60 % 60);
}
static QString count(int n, const QString &one) {
    return QString("%1 %2%3").arg(n).arg(one, n == 1 ? "" : "s");
}

struct Kind {
    const char *key, *title, *brief, *unit;
};
static const Kind kinds[] = {{"ppt", "Package power (PPT)", "PPT", " W"},      {"tctl", "Temperature limit", "limit", " °C"},
                             {"scalar", "Boost scalar", "scalar", "×"},          {"fmax", "Maximum boost", "boost", " MHz"},
                             {"tdc", "Sustained current (TDC)", "TDC", " A"},    {"edc", "Peak current (EDC)", "EDC", " A"}};

// "PPT 150 W, limit 85 °C, curve -30 to -10". Says how many cores the curve is for unless it is all of them.
static QString summary(const QJsonObject &settings, int cores) {
    QStringList parts;
    for (const Kind &k : kinds)
        if (settings[k.key].isDouble()) parts << QString("%1 %2%3").arg(k.brief).arg(settings[k.key].toInt()).arg(k.unit);
    const QJsonObject co = settings["co"].toObject();
    if (!co.isEmpty()) {
        int low = 1000, high = -1000;
        for (const QJsonValue &v : co) {
            low = std::min(low, v.toInt());
            high = std::max(high, v.toInt());
        }
        const QString range = low == high ? QString::number(low) : QString("%1 to %2").arg(low).arg(high);
        parts << (co.size() == 1 ? QString("core %1 curve %2").arg(co.begin().key(), range) : "curve " + range + (co.size() == cores ? QString() : QString(" on %1 cores").arg(co.size())));
    }
    return parts.join(", ");
}

class Card : public QFrame {
public:
    QVBoxLayout *body = new QVBoxLayout(this);
    QHBoxLayout *head = new QHBoxLayout;
    QLabel *aside = named("", "dim");
    explicit Card(const QString &heading) {
        setObjectName("card");
        body->setContentsMargins(16, 12, 16, 14);
        body->setSpacing(8);
        head->addWidget(named(heading, "cardTitle"));
        head->addStretch();
        aside->setTextFormat(Qt::RichText);
        head->addWidget(aside);
        body->addLayout(head);
    }
};

class Meter : public QWidget {
    double part = 0;
    QColor color;

public:
    explicit Meter(int height = 8, const QColor &color = ui::accent) : color(color) {
        setFixedHeight(height);
        setMinimumWidth(40);
    }
    void set(double value, double of) {
        part = of > 0 && !std::isnan(value) ? qBound(0., value / of, 1.) : 0;
        update();
    }

protected:
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        const double r = height() / 2.;
        p.setBrush(ui::track);
        p.drawRoundedRect(QRectF(rect()), r, r);
        if (part * width() < 0.5) return;
        p.setBrush(color);
        p.drawRoundedRect(QRectF(0, 0, std::max(2 * r, part * width()), height()), r, r);
    }
};

struct Sample {
    double t = 0, value[6];
};
enum Reading { Temp, Power, Tdc, Edc, Fastest, Average, Readings };
static const char *const sampleKeys[Readings] = {"temp_c", "ppt_w", "tdc_a", "edc_a", "mhz_max", "mhz_avg"};
static constexpr int Window = 300; // Seconds in the graphs

// The last minutes of one or two readings, drawn like the graphs of Cachy Pulse.
class Graph : public QWidget {
    const QVector<Sample> &data;
    struct Line {
        Reading reading;
        QColor color;
        QString name;
    };
    QVector<Line> lines;
    QString unit;
    double floor; // The smallest maximum of the axis
    int digits;
    double hover = -1;

public:
    double limit = NAN;
    Graph(const QVector<Sample> &data, const QString &unit, double floor, int digits) : data(data), unit(unit), floor(floor), digits(digits) {
        setMinimumHeight(96);
        setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Expanding);
        setMouseTracking(true);
    }
    Graph *add(Reading r, const QColor &c, const QString &name) {
        lines.append({r, c, name});
        return this;
    }

protected:
    QFont small() const {
        QFont f = font();
        f.setPixelSize(11);
        return f;
    }
    static double nice(double v) {
        const double base = std::pow(10, std::floor(std::log10(v)));
        for (double s : {1., 1.5, 2., 2.5, 3., 4., 5., 6., 8., 10.})
            if (base * s >= v * 0.999) return base * s;
        return base * 10;
    }
    double top() const {
        double high = floor;
        for (const Sample &s : data)
            for (const Line &l : lines)
                if (s.value[l.reading] > high) high = s.value[l.reading];
        return nice(high);
    }
    QRectF area(double top) const {
        const QFontMetrics fm(small());
        const double left = std::max(fm.horizontalAdvance(ui::num(top, 0) + unit), fm.horizontalAdvance(ui::num(top / 2, 0) + unit)) + 8;
        return QRectF(left, 6, width() - left - 7, height() - 9 - fm.height());
    }
    // Time at the right edge: the last sample, unless samples have stopped.
    double edge() const {
        const double clock = QDateTime::currentMSecsSinceEpoch() / 1000.;
        return clock - data.last().t > 4 ? clock : data.last().t;
    }
    int nearest(const QRectF &a) const {
        if (hover < a.left() - 4 || hover > a.right() + 6 || data.isEmpty()) return -1;
        const double want = edge() - (a.right() - hover) / a.width() * Window;
        int best = 0;
        for (int i = 0; i < data.size(); i++)
            if (std::abs(data[i].t - want) < std::abs(data[best].t - want)) best = i;
        return best;
    }
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setFont(small());
        const double high = top();
        const QRectF a = area(high);
        if (a.width() < 10 || a.height() < 10) return;
        for (int j = 0; j <= 2; j++) {
            const double y = std::round(a.bottom() - a.height() * j / 2) + 0.5;
            p.setPen(QPen(j ? ui::grid : ui::axis, 1));
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y));
            p.setPen(ui::ink3);
            p.drawText(QRectF(0, y - 8, a.left() - 6, 16), Qt::AlignRight | Qt::AlignVCenter, j ? ui::num(high * j / 2, 0) + unit : "0");
        }
        p.drawText(QRectF(a.left(), a.bottom() + 2, 80, 15), Qt::AlignLeft | Qt::AlignVCenter, QString("%1 min ago").arg(Window / 60));
        p.drawText(QRectF(a.right() - 60, a.bottom() + 2, 60, 15), Qt::AlignRight | Qt::AlignVCenter, "now");
        if (data.isEmpty()) return;
        const double end = edge();
        auto place = [&](const Sample &s, double v) {
            return QPointF(a.right() - (end - s.t) / Window * a.width(), a.bottom() - qBound(0., v / high, 1.) * a.height());
        };
        if (limit <= high) {
            const double y = std::round(a.bottom() - limit / high * a.height()) + 0.5;
            p.setPen(QPen(ui::ink3, 1, Qt::DashLine));
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y));
        }
        p.setClipRect(a.adjusted(-1, -6, 7, 1));
        for (const Line &l : lines) {
            QVector<QPolygonF> runs;
            double before = 0;
            bool open = false;
            for (const Sample &s : data) {
                const double v = s.value[l.reading];
                if (std::isnan(v)) {
                    open = false;
                    continue;
                }
                if (!open || s.t - before > 5) runs.append(QPolygonF());
                open = true;
                before = s.t;
                runs.last() << place(s, v);
            }
            for (const QPolygonF &run : runs) {
                if (lines.size() == 1 && run.size() > 1) {
                    QPolygonF shade = run;
                    shade << QPointF(run.last().x(), a.bottom()) << QPointF(run.first().x(), a.bottom());
                    QLinearGradient g(0, a.top(), 0, a.bottom());
                    QColor tint = l.color;
                    tint.setAlpha(70);
                    g.setColorAt(0, tint);
                    tint.setAlpha(4);
                    g.setColorAt(1, tint);
                    p.setPen(Qt::NoPen);
                    p.setBrush(g);
                    p.drawPolygon(shade);
                }
                p.setPen(QPen(l.color, 2, Qt::SolidLine, Qt::RoundCap, Qt::RoundJoin));
                p.setBrush(Qt::NoBrush);
                p.drawPolyline(run);
            }
            if (open) {
                p.setPen(QPen(ui::surface, 2));
                p.setBrush(l.color);
                p.drawEllipse(runs.last().last(), 4.5, 4.5);
            }
        }
        const int at = nearest(a);
        if (at < 0) return;
        const double x = place(data[at], 0).x();
        p.setPen(QPen(ui::ink3, 1));
        p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()));
        for (const Line &l : lines) {
            if (std::isnan(data[at].value[l.reading])) continue;
            p.setPen(QPen(ui::surface, 2));
            p.setBrush(l.color);
            p.drawEllipse(place(data[at], data[at].value[l.reading]), 4.5, 4.5);
        }
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        hover = e->position().x();
        const int at = nearest(area(top()));
        if (at < 0) QToolTip::hideText();
        else {
            const double age = edge() - data[at].t;
            QString text = QString("<b>%1</b> &nbsp;%2").arg(QDateTime::fromMSecsSinceEpoch(qint64(data[at].t * 1000)).toString("HH:mm:ss"),
                                                             ui::dim(age < 1 ? "latest" : ui::span(age) + " earlier"));
            for (const Line &l : lines)
                text += QString("<br>%1 %2 <b>%3</b>").arg(ui::swatch(l.color), l.name, ui::fmt(data[at].value[l.reading], unit, digits));
            QToolTip::showText(e->globalPosition().toPoint() + QPoint(14, 10), text, this);
        }
        update();
    }
    void leaveEvent(QEvent *) override {
        hover = -1;
        QToolTip::hideText();
        update();
    }
};

// One line at the top of the page.
class Strip : public QFrame {
    QLabel *text = plain();

public:
    QPushButton *dismiss = new QPushButton("Dismiss");
    Strip(const QColor &color, bool closes) {
        setObjectName("card");
        auto *row = new QHBoxLayout(this);
        row->setContentsMargins(16, 10, 16, 10);
        row->setSpacing(10);
        auto *mark = named("▲");
        setColor(mark, color);
        row->addWidget(mark, 0, Qt::AlignTop);
        row->addWidget(text, 1);
        row->addWidget(dismiss);
        dismiss->setVisible(closes);
        dismiss->setStyleSheet("padding:2px 10px;font-size:12px;");
        hide();
    }
    void show(const QString &s) {
        if (text->text() != s) text->setText(s);
        setAccessibleName(s);
        setVisible(!s.isEmpty());
    }
};

// What one core does and how its last test went.
class Tile : public QWidget {
    QString clock, rank, margin, verdict;
    QColor tone;

public:
    const int core;
    explicit Tile(int core) : core(core) {
        setMinimumSize(88, 82);
        setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    }
    void set(const QJsonObject &c, bool testing) {
        const QJsonObject test = c["test"].toObject();
        const QString result = test["result"].toString();
        clock = c["mhz"].isDouble() ? QString::number(qRound(c["mhz"].toDouble())) : QString("–");
        rank = c["rank"].isDouble() ? QString("Rank %1").arg(c["rank"].toInt()) : QString();
        margin = c["co"].isDouble() ? QString("Curve %1").arg(c["co"].toInt()) : QString();
        const bool stale = test["stale"].toBool();
        verdict = testing ? "◐ Testing" : result.isEmpty() ? (margin.isEmpty() ? "" : "○ Not tested") : stale ? "○ Outdated" : result == "passed" ? "● Passed" : result == "froze" ? "▲ Froze" : "▲ Failed";
        tone = testing ? ui::accent : result.isEmpty() || stale ? ui::ink3 : result == "passed" ? ui::good : ui::critical;
        QString more = "Not tested yet";
        if (!result.isEmpty())
            more = QString("Last test: %1 at %2, %3, %4%5")
                       .arg(result == "passed" ? "passed" : result == "froze" ? "the PC froze" : "failed").arg(test["co"].toInt()).arg(duration(test["seconds"].toInt()),
                            QDateTime::fromSecsSinceEpoch(qint64(test["time"].toDouble())).toString("d MMM HH:mm"), stale ? ". The curve has changed since" : "");
        if (!rank.isEmpty()) more += QString("\nPreferred core: rank %1, 1 is the fastest").arg(c["rank"].toInt());
        setToolTip(more);
        setAccessibleName(QString("Core %1, %2 MHz, %3, %4").arg(core).arg(clock, rank, margin));
        setAccessibleDescription(more);
        update();
    }

protected:
    void paintEvent(QPaintEvent *) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        p.setBrush(ui::raised);
        p.drawRoundedRect(rect(), 6, 6);
        const QRectF a = QRectF(rect()).adjusted(9, 6, -9, -6);
        QFont f = font();
        f.setPixelSize(11);
        p.setFont(f);
        p.setPen(ui::ink2);
        p.drawText(a, Qt::AlignLeft | Qt::AlignTop, QString("Core %1").arg(core));
        p.setPen(ui::ink3);
        const QFontMetricsF fm(f);
        const bool roomy = fm.horizontalAdvance(QString("Core %1  ").arg(core) + rank) <= a.width();
        p.drawText(a, Qt::AlignRight | Qt::AlignTop, roomy ? rank : QString(rank).replace("Rank ", "#"));
        p.setPen(tone);
        p.drawText(a, Qt::AlignLeft | Qt::AlignBottom, verdict);
        p.setPen(ui::ink2);
        p.drawText(a.adjusted(0, 0, 0, -15), Qt::AlignLeft | Qt::AlignBottom, margin);
        const double unitWidth = fm.horizontalAdvance(" MHz");
        f.setPixelSize(16);
        f.setWeight(QFont::DemiBold);
        p.setFont(f);
        p.setPen(ui::ink);
        const QRectF line(a.left(), a.top() + 13, a.width(), 22);
        p.drawText(line, Qt::AlignLeft | Qt::AlignVCenter, clock);
        const double x = QFontMetricsF(f).horizontalAdvance(clock);
        f.setPixelSize(11);
        f.setWeight(QFont::Normal);
        p.setFont(f);
        p.setPen(ui::ink2);
        if (x + unitWidth <= a.width()) p.drawText(line.adjusted(x, 2, 0, 2), Qt::AlignLeft | Qt::AlignVCenter, " MHz");
    }
};

class TuningPage : public QWidget {
    using Reply = std::function<void(const QJsonObject &)>;
    struct Live {
        QLabel *hero, *foot;
        Meter *meter;
        Graph *graph;
        QWidget *card;
        Reading reading;
        const char *limit;
        QString unit;
    };
    struct Knob {
        const Kind *kind;
        QLabel *name, *state;
        QSlider *slider;
        QSpinBox *spin;
    };
    struct CoreKnob {
        int core;
        QLabel *name, *state;
        QSpinBox *spin;
        QPushButton *pick; // In the stability test
        Tile *tile;
    };
    QJsonObject state;
    QJsonArray profiles, events;
    QVector<Sample> samples;
    QMap<QString, int> edits; // What the user has set and not kept yet: "ppt", or "co3" for core 3
    QList<int> cores;         // The cores that the page is built for
    int misses = 0, acting = 0, sinceLists = 0;
    bool asking = false, reached = false, elevated = false;
    QString chosen;           // Profile
    QElapsedTimer trialSeen;

    Strip *problemLine = new Strip(ui::critical, false), *noticeLine = new Strip(ui::warning, true), *errorLine = new Strip(ui::serious, true);
    QFrame *trialBox = new QFrame;
    QLabel *trialLeft = named("", "hero"), *trialTitle = named("", "cardTitle"), *trialText = plain(), *trialNote = plain("dim");
    Meter *trialMeter = new Meter(6);
    QPushButton *keep = new QPushButton("Keep"), *undo = new QPushButton("Undo now");

    QVector<Live> live;
    Card *clockCard = new Card("Clock speed"), *coreCard = new Card("Cores"), *limitCard = new Card("Power, temperature and boost"), *curveCard = new Card("Curve Optimizer"),
         *tryCard = new Card("Try"), *profileCard = new Card("Profiles"), *testCard = new Card("Stability test"), *aiCard = new Card("AI assistance"), *logCard = new Card("Change log");
    QLabel *clockKey = named("");
    QScrollArea *area = new QScrollArea; // Everything but the lines at the top
    QVBoxLayout *coreRows = new QVBoxLayout, *curveRows = new QVBoxLayout, *pickRows = new QVBoxLayout;
    QVector<QLabel *> ccdNames;
    QVector<Knob> knobs;
    QVector<CoreKnob> coreKnobs;
    QLabel *readOnly = plain(), *liveOnly = plain("dim");
    QPushButton *limits = new QPushButton("Safety limits");

    QSlider *allSlider = new QSlider(Qt::Horizontal);
    QSpinBox *allSpin = new QSpinBox;
    QLabel *allName = named("All cores");
    QLabel *allState = plain("dim");
    QPushButton *equal = new QPushButton("Make equal");

    QLabel *tryText = plain(), *resetText = plain("dim");
    QComboBox *tryTime = new QComboBox;
    QPushButton *tryNow = new QPushButton("Try changes"), *discard = new QPushButton("Discard changes"), *reset = new QPushButton("Undo all tuning");

    enum { Name, What, Stand, ProfileColumns };
    QTableWidget *profileTable = new QTableWidget(0, ProfileColumns), *log = new QTableWidget(0, 3);
    QPushButton *load = new QPushButton("Load into controls"), *boot = new QPushButton("Apply at start"), *erase = new QPushButton("Delete"), *save = new QPushButton("Save");
    QComboBox *saveName = new QComboBox;
    QLabel *profileHint = plain("dim");

    QComboBox *testTime = new QComboBox, *workload = new QComboBox;
    QPushButton *everyCore = new QPushButton("All cores"), *noCore = new QPushButton("None"), *testNow = new QPushButton("Start test"), *stopTest = new QPushButton("Stop");
    QLabel *testText = plain();
    Meter *testMeter = new Meter(8, ui::blue);

    QCheckBox *allowAi = new QCheckBox("Allow AI tuning");
    QComboBox *aiTime = new QComboBox;
    QLabel *aiState = named("");
    QPushButton *copy = new QPushButton("Copy command");

    // ---- Talking to the service ----

    void request(const QJsonObject &body, int timeout, const Reply &then) {
        auto *s = new QLocalSocket(this);
        auto finish = [s, then](const QByteArray &line) {
            if (s->property("done").toBool()) return;
            s->setProperty("done", true);
            s->deleteLater();
            then(QJsonDocument::fromJson(line).object());
        };
        connect(s, &QLocalSocket::connected, s, [s, body] { s->write(QJsonDocument(body).toJson(QJsonDocument::Compact) + "\n"); });
        connect(s, &QLocalSocket::readyRead, s, [s, finish] { if (s->canReadLine()) finish(s->readLine()); });
        connect(s, &QLocalSocket::errorOccurred, s, [s, finish] { finish(s->canReadLine() ? s->readLine() : QByteArray()); });
        QTimer::singleShot(timeout, s, [finish] { finish({}); });
        s->connectToServer(socketPath());
    }
    static QString failure(const QJsonObject &r) {
        if (r.isEmpty()) return "The CPU tuning service did not answer. What this page shows is what it last reported.";
        return r["error"].toString("The CPU tuning service refused this without saying why.");
    }
    // Ask the service to do something, as the user.
    void act(QJsonObject body, const Reply &then = {}) {
        body["actor"] = "user";
        acting++;
        errorLine->show({});
        render();
        request(body, 20000, [this, then](const QJsonObject &r) {
            acting--;
            if (!r["ok"].toBool()) errorLine->show(failure(r));
            else if (then) then(r);
            render();
            poll();
            fetchLists();
        });
    }
    static bool canElevate() { return !QStandardPaths::findExecutable("pkexec").isEmpty(); }
    // The same for what only root may ask. The password prompt may stay open for as long as the user likes.
    void admin(QJsonObject body) {
        body["actor"] = "user";
        elevated = true;
        errorLine->show({});
        render();
        auto *p = new QProcess(this);
        auto done = [this, p](const QString &error) {
            if (!elevated || p->property("done").toBool()) return;
            p->setProperty("done", true);
            p->deleteLater();
            elevated = false;
            errorLine->show(error);
            render();
            poll();
            fetchLists();
        };
        connect(p, &QProcess::errorOccurred, this, [done](QProcess::ProcessError e) {
            if (e == QProcess::FailedToStart) done("Could not start pkexec, which asks for the administrator password.");
        });
        connect(p, &QProcess::finished, this, [p, done](int code, QProcess::ExitStatus how) {
            const QJsonObject r = QJsonDocument::fromJson(p->readAllStandardOutput().trimmed()).object();
            const QString said = QString::fromUtf8(p->readAllStandardError()).trimmed().section('\n', -1).left(300);
            if (r["ok"].toBool() || (how == QProcess::NormalExit && code == 126)) done({}); // 126: the prompt was closed
            else if (!r.isEmpty()) done(failure(r));
            else if (code == 127) done("Nothing was changed, because the administrator password was not accepted.");
            else done(code || how != QProcess::NormalExit ? (said.isEmpty() ? "The change was not made." : said) : QString());
        });
        p->start("pkexec", {program, "admin", QString::fromUtf8(QJsonDocument(body).toJson(QJsonDocument::Compact))});
        p->closeWriteChannel();
    }
    void poll() {
        if (asking) return;
        asking = true;
        request({{"op", "status"}}, 4000, [this](const QJsonObject &r) {
            asking = false;
            if (r["ok"].toBool()) {
                misses = 0;
                reached = true;
                state = r;
                trialSeen.start();
                settle();
            } else if (++misses < 2 && reached) return; // One late answer is no news.
            else {
                reached = false;
                state = {};
            }
            render();
        });
        const double age = samples.isEmpty() ? Window : QDateTime::currentMSecsSinceEpoch() / 1000. - samples.last().t;
        request({{"op", "telemetry"}, {"seconds", age > 0 && age < Window - 5 ? int(age) + 5 : Window}}, 4000, [this](const QJsonObject &r) {
            for (const QJsonValue &v : r["samples"].toArray()) {
                Sample s;
                s.t = v["t"].toDouble();
                if (!samples.isEmpty() && s.t <= samples.last().t) continue;
                for (int i = 0; i < Readings; i++) s.value[i] = v[sampleKeys[i]].toDouble(NAN);
                samples.append(s);
            }
            while (!samples.isEmpty() && samples.last().t - samples.first().t > Window) samples.removeFirst();
            renderLive();
        });
    }
    void fetchLists() {
        sinceLists = 0;
        request({{"op", "profiles"}}, 4000, [this](const QJsonObject &r) {
            if (!r["ok"].toBool() || r["profiles"].toArray() == profiles) return;
            profiles = r["profiles"].toArray();
            fillProfiles();
            render();
        });
        request({{"op", "history"}, {"limit", 50}}, 4000, [this](const QJsonObject &r) {
            if (!r["ok"].toBool() || r["events"].toArray() == events) return;
            events = r["events"].toArray();
            fillLog();
        });
    }

    // ---- Settings: what is, and what the user has changed ----

    static QString coreKey(int core) { return "co" + QString::number(core); }
    QJsonObject control(const QString &key) const { return state["controls"][key.startsWith("co") ? QString("co") : key].toObject(); }
    bool writable(const QString &key) const { return reached && control(key)["writable"].toBool(); }
    static QJsonValue pick(const QJsonObject &settings, const QString &key) {
        return key.startsWith("co") ? settings["co"][key.mid(2)] : settings[key];
    }
    QJsonValue current(const QString &key) const { return pick(state["current"].toObject(), key); }
    int shown(const QString &key) const { return edits.value(key, current(key).toInt()); }
    bool changed(const QString &key) const { return edits.contains(key) && (!current(key).isDouble() || edits[key] != current(key).toInt()); }
    QStringList keys() const {
        QStringList all;
        for (const Kind &k : kinds) all << k.key;
        for (int c : cores) all << coreKey(c);
        return all;
    }
    // Forget changes that have become the present state. While a trial runs they are only borrowed: if it is
    // undone, they are shown as changes again and can be adjusted.
    void settle() {
        if (state["trial"].isObject()) return;
        for (const QString &k : edits.keys())
            if (!changed(k)) edits.remove(k);
    }
    void edit(const QString &key, int value) {
        edits[key] = value;
        settle();
        render();
    }
    void editAll(int value) {
        for (int c : cores) edits[coreKey(c)] = value;
        settle();
        render();
    }
    static void put(QJsonObject &settings, const QString &key, int value) {
        if (!key.startsWith("co")) {
            settings[key] = value;
            return;
        }
        QJsonObject co = settings["co"].toObject();
        co[key.mid(2)] = value;
        settings["co"] = co;
    }
    QJsonObject changes() const {
        QJsonObject s;
        for (const QString &k : edits.keys())
            if (changed(k) && writable(k)) put(s, k, edits[k]);
        return s;
    }
    QJsonObject everything() const {
        QJsonObject s;
        for (const QString &k : keys())
            if (writable(k) && (edits.contains(k) || current(k).isDouble())) put(s, k, shown(k));
        return s;
    }
    QJsonObject profile(const QString &name) const {
        for (const QJsonValue &p : profiles)
            if (p["name"].toString() == name) return p.toObject();
        return {};
    }

    // ---- Showing it ----

    // Set a number without disturbing somebody who is typing one or dragging.
    static void place(QSpinBox *spin, QSlider *slider, int low, int high, int value) {
        low = std::min(low, value); // A value from outside the limits is shown as it is.
        high = std::max(high, value);
        const bool typing = spin->hasFocus() && spin->cleanText() != QString::number(spin->value());
        if (!typing) {
            QSignalBlocker quiet(spin);
            if (spin->minimum() != low || spin->maximum() != high) spin->setRange(low, high);
            if (spin->value() != value) spin->setValue(value);
        }
        if (slider && !slider->isSliderDown()) {
            QSignalBlocker quiet(slider);
            slider->setRange(low, high);
            slider->setValue(value);
        }
    }
    void place(const QString &key, QSpinBox *spin, QSlider *slider) {
        const QJsonObject c = control(key);
        const int value = shown(key);
        place(spin, slider, c["min"].toInt(value), c["max"].toInt(value), value);
    }
    static void hint(QWidget *w, bool enabled) { if (w->isEnabled() != enabled) w->setEnabled(enabled); }

    void renderLive() {
        const QJsonObject now = state["live"].toObject(), set = state["current"].toObject();
        const char *const from[] = {"temp_c", "ppt_w", "tdc_a", "edc_a"};
        // Without the driver there are clocks and temperature only. Show those, not three empty cards.
        const bool electric = !reached || now["ppt_w"].isDouble() || now["tdc_a"].isDouble() || now["edc_a"].isDouble() || state["problem"].isString();
        for (const Live &l : live) {
            const double v = now[from[l.reading]].toDouble(NAN), limit = set[l.limit].toDouble(NAN);
            l.hero->setText(ui::hero(ui::num(v), std::isnan(limit) ? l.unit.trimmed() : QString("of %1%2").arg(limit, 0, 'f', 0).arg(l.unit)));
            l.meter->set(v, limit);
            l.meter->setVisible(!std::isnan(limit));
            double peak = NAN;
            for (const Sample &s : samples) peak = std::fmax(peak, s.value[l.reading]);
            l.foot->setText((v >= limit * 0.99 ? colored(ui::warning, "▲ At its limit") + " &nbsp;·&nbsp; " : QString()) + "Peak " + ui::fmt(peak, l.unit));
            l.graph->limit = limit;
            l.graph->update();
            l.card->setVisible(l.reading == Temp || electric);
        }
        clockCard->setVisible(!electric);
        if (!electric) {
            const Sample *last = samples.isEmpty() ? nullptr : &samples.last();
            clockKey->setText(QString("%1 %2 <b>%3</b> &nbsp; %4 %5 <b>%6</b>")
                                  .arg(ui::swatch(ui::blue), ui::dim("Average"), last ? ui::fmt(last->value[Average], " MHz", 0) : "–", ui::swatch(ui::orange), ui::dim("Fastest core"),
                                       last ? ui::fmt(last->value[Fastest], " MHz", 0) : "–"));
            clockCard->update();
        }
    }
    void render() {
        const QJsonObject trial = state["trial"].toObject(), test = state["test"].toObject(), ai = state["ai"].toObject();
        const bool idle = reached && !acting, busy = !trial.isEmpty() || !test.isEmpty(), root = canElevate();
        QString problem = state["problem"].toString();
        if (!reached && misses)
            problem = QFile::exists(unit) || qEnvironmentVariableIsSet("TUNING_SOCKET") ? "The CPU tuning service is not answering. Check it with: systemctl status cachy-cpu-tuning"
                                          : "CPU tuning is not set up yet. Set it up in Settings, under Plugins.";
        problemLine->show(problem);
        area->setVisible(reached);
        noticeLine->show(state["notice"].toString());
        noticeLine->dismiss->setEnabled(idle);
        build();
        renderLive();
        renderTrial();

        const QJsonArray list = state["cores"].toArray();
        const QJsonObject now = state["live"].toObject();
        for (int i = 0; i < coreKnobs.size() && i < list.size(); i++)
            coreKnobs[i].tile->set(list[i].toObject(), !test.isEmpty() && test["core"].toInt(-1) == coreKnobs[i].core);
        for (int i = 0; i < ccdNames.size(); i++) {
            const QJsonValue t = now["ccd_temps_c"][i];
            ccdNames[i]->setText(QString("CCD %1").arg(i + 1) + (t.isDouble() ? " &nbsp;·&nbsp; " + ui::fmt(t.toDouble(), " °C") : QString()));
        }
        QStringList rails;
        if (now["soc_v"].isDouble()) rails << "SoC " + ui::fmt(now["soc_v"].toDouble(), " V", 2);
        if (now["fclk_mhz"].isDouble()) rails << "Fabric " + ui::fmt(now["fclk_mhz"].toDouble(), " MHz", 0);
        if (now["mclk_mhz"].isDouble()) rails << "Memory " + ui::fmt(now["mclk_mhz"].toDouble(), " MHz", 0);
        coreCard->aside->setText(rails.join(" &nbsp;·&nbsp; "));

        // Controls. One reason that holds for all of them is said once.
        bool any = false, same = true;
        QString reason;
        const QJsonObject controls = state["controls"].toObject();
        for (const QJsonValue &c : controls) {
            any |= c["writable"].toBool();
            if (reason.isEmpty()) reason = c["reason"].toString();
            same &= c["reason"].toString() == reason;
        }
        same &= !any && !controls.isEmpty();
        const bool readings = reached && !any && !state["problem"].isString();
        const bool driver = !readings || now["ppt_w"].isDouble();
        readOnly->setText(driver ? (same ? reason : QString())
                                 : "Setup can add power readings and tuning." +
                                       (same && !reason.isEmpty() ? " " + reason : QString()));
        readOnly->setVisible(!readOnly->text().isEmpty());
        liveOnly->setVisible(!readings);
        for (const Knob &k : knobs) {
            const QString key = k.kind->key;
            const bool on = writable(key), known = edits.contains(key) || current(key).isDouble();
            place(key, k.spin, k.slider);
            const QString none = known ? QString() : "–";
            if (k.spin->specialValueText() != none) k.spin->setSpecialValueText(none); // It would undo what is being typed.
            k.slider->setVisible(k.slider->minimum() < k.slider->maximum());
            for (QWidget *w : {static_cast<QWidget *>(k.name), static_cast<QWidget *>(k.slider), static_cast<QWidget *>(k.spin)}) hint(w, on);
            mark(key, k.spin, k.state, on ? control(key)["min"].toInt() == control(key)["max"].toInt() ? QString("The safety limits allow only this value.") : QString("%1 to %2%3").arg(control(key)["min"].toInt()).arg(control(key)["max"].toInt()).arg(k.kind->unit)
                                          : !reached || same ? QString() : control(key)["reason"].toString("Cannot be changed on this PC."));
        }
        hint(limits, idle && any && root && !elevated);
        limits->setVisible(!readings);
        limitCard->aside->setText(readings || root ? QString() : "Changing the safety limits needs pkexec, which is missing");

        const bool curve = writable("co") && !cores.isEmpty();
        int low = 1000, high = -1000, sum = 0, edited = 0;
        for (const CoreKnob &k : coreKnobs) {
            const QString key = coreKey(k.core);
            const int v = shown(key);
            low = std::min(low, v);
            high = std::max(high, v);
            sum += v;
            edited += changed(key);
            place(key, k.spin, nullptr);
            hint(k.spin, curve);
            hint(k.name, curve);
            mark(key, k.spin, k.state, {});
        }
        if (!cores.isEmpty()) {
            const QJsonObject c = control("co");
            const int mean = low == high ? low : qRound(sum / double(cores.size()));
            place(allSpin, allSlider, c["min"].toInt(mean), c["max"].toInt(mean), mean);
            setColor(allSpin, edited == cores.size() && low == high ? ui::accent : QColor());
            allState->setText(!reached || same ? QString() : !curve ? c["reason"].toString("Cannot be changed on this PC.") : low == high ? QString("%1 to %2").arg(c["min"].toInt()).arg(c["max"].toInt())
                                                                                                           : QString("Cores differ, %1 to %2").arg(low).arg(high));
        }
        equal->setVisible(curve && low != high);
        equal->setText(QString("Set all to %1").arg(allSpin->value()));
        hint(allName, curve);
        hint(allSpin, curve);
        hint(allSlider, curve);
        curveCard->setVisible(!readings || driver);
        curveCard->aside->setText(edited ? colored(ui::accent, "● " + count(edited, "core") + " changed") : QString());

        // Try
        const QJsonObject wanted = changes();
        int n = 0;
        QStringList what;
        for (const Kind &k : kinds)
            if (wanted.contains(k.key)) {
                n++;
                what << QString("%1 %2 to %3%4").arg(k.brief, current(k.key).isDouble() ? QString::number(current(k.key).toInt()) : "–").arg(wanted[k.key].toInt()).arg(k.unit);
            }
        const QJsonObject co = wanted["co"].toObject();
        if (!co.isEmpty()) {
            n += co.size();
            what << summary({{"co", co}}, int(cores.size()));
        }
        tryCard->setVisible(!readings || driver);
        tryCard->aside->setText(n ? colored(ui::accent, "● " + count(n, "change") + " not applied") : QString());
        tryText->setText(!trial.isEmpty() ? "A trial is running. Keep it or undo it at the top of the page." : !test.isEmpty() ? "A stability test is running. Settings can be tried after it."
                         : n ? what.join(", ") + "." : "Change a value above or load a profile, then try it here.");
        hint(tryNow, idle && n && !busy);
        hint(tryTime, reached && any);
        hint(discard, !edits.isEmpty() && n);
        bool tuned = false;
        const QJsonObject base = state["baseline"].toObject();
        for (const QString &k : keys()) tuned |= writable(k) && pick(base, k).isDouble() && pick(base, k) != current(k);
        reset->setVisible(trial.isEmpty());
        hint(reset, idle && !busy && tuned);
        resetText->setText(!trial.isEmpty() || !reached || !any ? QString() : tuned ? "Goes back to the values that the CPU started with." : "Nothing is tuned. The CPU runs with the values it started with.");

        // Profiles
        const QJsonObject p = profile(chosen);
        const QString atStart = state["boot_profile"].toString();
        profileCard->setVisible(!readings || driver);
        const bool isBoot = !p.isEmpty() && atStart == chosen, ready = p["tested"].toBool() && !p["draft"].toBool();
        hint(load, reached && any && !p.isEmpty());
        hint(erase, idle && !p.isEmpty() && !p["builtin"].toBool());
        boot->setText(isBoot ? "Do not apply at start" : "Apply at start");
        hint(boot, idle && root && !elevated && (isBoot || ready));
        QString why;
        if (elevated) why = "Waiting for the administrator password.";
        else if (p.isEmpty()) why = "Choose a profile.";
        else if (!root) why = "Applying a profile at start needs pkexec, which is missing on this PC.";
        else if (isBoot) why = "Applied each time the PC starts.";
        else if (p["draft"].toBool()) why = "A draft from AI. Load it, try it, and save it under a name to make it yours.";
        else if (!ready) why = "Can be applied at start after every core passes a test of 10 minutes with its curve.";
        else why = "Every core passed a test of 10 minutes with this curve, so it can be applied at start.";
        if (!p["note"].toString().isEmpty()) why = p["note"].toString() + "\n" + why;
        profileHint->setText(why);
        profileCard->aside->setText(atStart.isEmpty() ? QString("nothing is applied at start") : "at start: " + atStart.toHtmlEscaped());
        const QJsonObject old = profile(saveName->currentText().trimmed());
        save->setText(old.isEmpty() || old["builtin"].toBool() ? "Save" : "Replace");
        save->setToolTip(old["builtin"].toBool() ? "Built-in profiles cannot be replaced" : "");
        hint(save, idle && any && !saveName->currentText().trimmed().isEmpty() && !old["builtin"].toBool());
        hint(saveName, reached && any);

        renderTest(test, idle && any);
        testCard->setVisible(!readings || driver);

        // AI
        const bool allowed = ai["allowed"].toBool();
        if (!acting) allowAi->setChecked(allowed);
        hint(allowAi, idle && (any || allowed));
        hint(aiTime, idle && any);
        const QJsonValue left = ai["expires_in_s"];
        aiState->setText(!allowed ? QString() : colored(ui::good, "● On") + (left.isDouble() ? " &nbsp;" + ui::dim(left.toInt() < 60 ? "less than a minute left" : duration(left.toInt() / 60 * 60) + " left") : QString()));
    }
    // Show that a value was changed but not applied, or else a quiet remark.
    void mark(const QString &key, QSpinBox *spin, QLabel *text, const QString &quiet) {
        const bool on = changed(key) && writable(key);
        setColor(spin, on ? ui::accent : QColor());
        setColor(text, on ? ui::accent : QColor());
        text->setText(!on ? quiet : key.startsWith("co") ? QString("● was %1").arg(current(key).isDouble() ? QString::number(current(key).toInt()) : "–")
                                                         : QString("● Not applied, now %1%2").arg(current(key).toInt()).arg(spin->suffix()));
        spin->setAccessibleDescription(text->text());
    }
    void renderTrial() {
        const QJsonObject trial = state["trial"].toObject();
        trialBox->setVisible(!trial.isEmpty());
        if (trial.isEmpty()) return;
        const bool waits = state["test"].isObject(), byAi = trial["actor"].toString() == "ai";
        const double total = trial["total_s"].toDouble(), left = std::max(0., trial["remaining_s"].toDouble() - (waits ? 0 : trialSeen.elapsed() / 1000.));
        trialLeft->setText(waits ? ui::hero("–", "") : left >= 60 ? QString("%1:%2").arg(int(std::ceil(left)) / 60).arg(int(std::ceil(left)) % 60, 2, 10, QChar('0')) : ui::hero(QString::number(std::ceil(left)), "s"));
        trialLeft->setAccessibleName(QString("%1 seconds left").arg(std::ceil(left)));
        trialMeter->set(waits ? total : left, total);
        trialTitle->setText((byAi ? "Trial started by AI. " : "Your trial. ") + QString(waits ? "It can be kept after the stability test, and the countdown waits for it." : "Goes back by itself unless you keep it."));
        trialText->setText(summary(trial["settings"].toObject(), int(cores.size())));
        trialNote->setText(trial["note"].toString());
        trialNote->setVisible(!trialNote->text().isEmpty());
        hint(keep, !acting && !waits); // The service wants the test to end first.
        hint(undo, !acting);
    }
    void renderTest(const QJsonObject &test, bool idle) {
        QStringList picked;
        for (const CoreKnob &k : coreKnobs) {
            if (k.pick->isChecked()) picked << QString::number(k.core);
            hint(k.pick, reached && test.isEmpty());
        }
        const int each = testTime->currentData().toInt();
        for (QWidget *w : {static_cast<QWidget *>(testTime), static_cast<QWidget *>(workload), static_cast<QWidget *>(everyCore), static_cast<QWidget *>(noCore)}) hint(w, reached && test.isEmpty());
        testNow->setVisible(test.isEmpty());
        stopTest->setVisible(!test.isEmpty());
        testMeter->setVisible(!test.isEmpty());
        hint(testNow, idle && !picked.isEmpty());
        hint(stopTest, !acting);
        testCard->aside->setText(test.isEmpty() ? QString() : test["actor"].toString() == "ai" ? "started by AI" : "started by you");
        if (test.isEmpty()) {
            testText->setText(!reached ? QString() : picked.isEmpty() ? "Choose at least one core." : QString("%1, %2 in all. Save your work first: an unstable core can freeze the PC.")
                                                                          .arg(count(int(picked.size()), "core"), duration(each * int(picked.size()))));
            return;
        }
        const int all = int(test["cores"].toArray().size()), done = int(test["done"].toArray().size());
        const double left = test["remaining_s"].toDouble(), total = std::max(1., test["seconds"].toDouble() * all); // Both for all cores
        testMeter->set(total - left, total);
        testText->setText(QString("Testing core %1. %2 of %3 done, %4 left in all, workload %5.")
                              .arg(test["core"].toInt()).arg(done).arg(count(all, "core"), duration(int(left)), test["workload"].toString()));
        testMeter->setAccessibleName(testText->text());
    }

    // ---- Tables ----

    static void cell(QTableWidget *t, int row, int column, const QString &text, const QColor &color = ui::ink) {
        auto *i = new QTableWidgetItem(text);
        i->setForeground(color);
        i->setToolTip(text.size() > 40 ? "<qt>" + text.toHtmlEscaped() + "</qt>" : QString());
        t->setItem(row, column, i);
    }
    static void fit(QTableWidget *t, int most) {
        t->setFixedHeight(t->horizontalHeader()->sizeHint().height() + qBound(1, t->rowCount(), most) * t->verticalHeader()->defaultSectionSize() + 4);
    }
    void fillProfiles() {
        QSignalBlocker quiet(profileTable);
        profileTable->setRowCount(int(profiles.size()));
        int row = 0, at = -1;
        for (const QJsonValue &p : profiles) {
            const bool draft = p["draft"].toBool();
            cell(profileTable, row, Name, p["name"].toString());
            cell(profileTable, row, What, summary(p["settings"].toObject(), int(cores.size())), ui::ink2);
            cell(profileTable, row, Stand, draft ? "◇ Draft from AI" : p["builtin"].toBool() ? "Built in" : p["tested"].toBool() ? "● Tested" : "○ Not tested",
                 draft ? ui::accent : p["tested"].toBool() && !p["builtin"].toBool() ? ui::good : ui::ink2);
            if (p["name"].toString() == chosen) at = row;
            row++;
        }
        if (at < 0) chosen.clear();
        profileTable->setCurrentCell(at, at < 0 ? -1 : 0);
        fit(profileTable, 8);
    }
    void fillLog() {
        const int seen = log->verticalScrollBar()->value();
        log->setRowCount(int(events.size()));
        int row = 0;
        for (const QJsonValue &e : events) {
            const QString who = e["actor"].toString();
            const bool error = e["kind"].toString() == "error";
            cell(log, row, 0, QDateTime::fromSecsSinceEpoch(qint64(e["time"].toDouble())).toString("d MMM, HH:mm:ss"), ui::ink2);
            cell(log, row, 1, who == "user" ? "You" : who == "ai" ? "AI" : "Service", who == "ai" ? ui::accent : ui::ink);
            cell(log, row, 2, (error ? "▲ " : "") + e["text"].toString(), error ? ui::warning : ui::ink);
            row++;
        }
        fit(log, 8);
        log->verticalScrollBar()->setValue(seen);
    }

    // ---- Building ----

    static QPushButton *plainButton(QPushButton *b) {
        b->setFocusPolicy(Qt::TabFocus); // A click should not leave the focus frame behind.
        b->setCursor(Qt::PointingHandCursor);
        return b;
    }
    static QHBoxLayout *line(std::initializer_list<QWidget *> widgets) {
        auto *row = new QHBoxLayout;
        row->setSpacing(8);
        for (QWidget *w : widgets) row->addWidget(w);
        row->addStretch();
        return row;
    }
    void calm(QWidget *w) { // The wheel scrolls the page. It changes a value only after a click on it.
        w->setFocusPolicy(Qt::StrongFocus);
        w->installEventFilter(this);
    }
    static void choices(QComboBox *box, std::initializer_list<int> seconds, int chosen, const QString &suffix = {}) {
        for (int s : seconds) box->addItem(duration(s) + suffix, s);
        box->setCurrentIndex(box->findData(chosen));
    }
    static void table(QTableWidget *t, const QStringList &titles) {
        t->setHorizontalHeaderLabels(titles);
        t->verticalHeader()->hide();
        t->verticalHeader()->setDefaultSectionSize(26);
        t->setShowGrid(false);
        t->setEditTriggers(QAbstractItemView::NoEditTriggers);
        t->setSelectionBehavior(QAbstractItemView::SelectRows);
        t->setSelectionMode(QAbstractItemView::SingleSelection);
        t->setTabKeyNavigation(false);
        t->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        t->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft | Qt::AlignVCenter);
        t->horizontalHeader()->setHighlightSections(false);
        t->horizontalHeader()->setSectionsClickable(false);
        fit(t, 1);
    }
    static void clear(QLayout *layout) {
        while (QLayoutItem *i = layout->takeAt(0)) {
            if (i->widget()) i->widget()->deleteLater();
            if (i->layout()) clear(i->layout());
            delete i;
        }
    }
    // The parts with one item per core, once the cores are known.
    void build() {
        const QJsonArray list = state["cores"].toArray();
        QList<int> found;
        for (const QJsonValue &c : list) found << c["core"].toInt();
        if (found == cores || found.isEmpty()) return;
        cores = found;
        coreKnobs.clear();
        ccdNames.clear();
        for (QVBoxLayout *l : {coreRows, curveRows, pickRows}) clear(l);
        int ccd = -1, column = 0;
        QGridLayout *tiles = nullptr, *margins = nullptr, *picks = nullptr;
        for (const QJsonValue &c : list) {
            if (c["ccd"].toInt() != ccd) {
                ccd = c["ccd"].toInt();
                column = 0;
                while (ccdNames.size() <= ccd) {
                    ccdNames.append(named("", "dim"));
                    ccdNames.last()->setTextFormat(Qt::RichText);
                }
                coreRows->addWidget(ccdNames[ccd]);
                curveRows->addWidget(named(QString("CCD %1").arg(ccd + 1), "dim"));
                for (auto [grid, into] : {std::pair(&tiles, coreRows), std::pair(&margins, curveRows), std::pair(&picks, pickRows)}) {
                    into->addLayout(*grid = new QGridLayout);
                    (*grid)->setSpacing(6);
                    for (int i = 0; i < 8; i++) (*grid)->setColumnStretch(i, 1);
                }
            }
            const int core = c["core"].toInt(), row = column / 8, at = column % 8;
            CoreKnob k{core, named(QString("Core %1").arg(core), "dim"), named("", "dim"), new QSpinBox, new QPushButton(QString::number(core)), new Tile(core)};
            tiles->addWidget(k.tile, row, at);
            k.spin->setAccessibleName(QString("Curve Optimizer of core %1").arg(core));
            k.spin->setMinimumWidth(70);
            k.name->setBuddy(k.spin);
            calm(k.spin);
            k.state->setMinimumHeight(k.state->fontMetrics().height());
            auto *box = new QVBoxLayout;
            box->setSpacing(2);
            box->addWidget(k.name);
            box->addWidget(k.spin);
            box->addWidget(k.state);
            margins->addLayout(box, row, at);
            connect(k.spin, &QSpinBox::valueChanged, this, [this, core](int v) { edit(coreKey(core), v); });
            k.pick->setCheckable(true);
            k.pick->setChecked(true);
            k.pick->setAccessibleName(QString("Test core %1").arg(core));
            k.pick->setStyleSheet("padding:4px 0;min-width:30px;");
            picks->addWidget(plainButton(k.pick), row, at);
            connect(k.pick, &QPushButton::toggled, this, [this] { render(); });
            coreKnobs.append(k);
            column++;
        }
        setTabOrders();
    }
    void setTabOrders() {
        QWidget *last = equal;
        for (const CoreKnob &k : coreKnobs) {
            setTabOrder(last, k.spin);
            last = k.spin;
        }
        last = noCore;
        for (const CoreKnob &k : coreKnobs) {
            setTabOrder(last, k.pick);
            last = k.pick;
        }
    }
    QWidget *liveCard(const QString &title, Reading r, const char *limit, const QString &unit, const QColor &color, double floor) {
        auto *c = new Card(title);
        Live l{named("", "hero"), named("", "dim"), new Meter(8, color), new Graph(samples, unit, floor, 1), c, r, limit, unit};
        l.graph->add(r, color, title)->setAccessibleName(title + ", last 5 minutes");
        c->body->addWidget(l.hero);
        c->body->addWidget(l.graph, 1);
        c->body->addWidget(l.meter);
        c->body->addWidget(l.foot);
        live.append(l);
        return c;
    }
    void loadProfile() {
        const QJsonObject settings = profile(chosen)["settings"].toObject();
        QStringList left;
        edits.clear();
        for (const QString &k : keys()) {
            const QJsonValue v = pick(settings, k);
            if (!v.isDouble()) continue;
            if (writable(k)) edits[k] = v.toInt();
            else if (v.toInt() != current(k).toInt() && !k.startsWith("co")) left << k.toUpper();
        }
        settle();
        errorLine->show(left.isEmpty() ? QString() : "Left out what cannot be changed on this PC: " + left.join(", ") + ".");
        render();
    }
    void askLimits() {
        auto *d = new QDialog(this);
        d->setAttribute(Qt::WA_DeleteOnClose);
        d->setWindowTitle("Safety limits");
        auto *v = new QVBoxLayout(d);
        v->setContentsMargins(18, 16, 18, 16);
        v->setSpacing(10);
        auto *text = named("No trial or profile, yours or from AI, can go beyond these. Changing them needs an administrator password.", "dim");
        text->setWordWrap(true);
        v->addWidget(text);
        auto *grid = new QGridLayout;
        grid->setHorizontalSpacing(10);
        grid->setVerticalSpacing(8);
        grid->addWidget(named("From", "dim"), 0, 1);
        grid->addWidget(named("To", "dim"), 0, 2);
        struct Bound {
            QString key;
            QSpinBox *low, *high;
            int was[2];
        };
        QVector<Bound> bounds;
        auto add = [&](const QString &key, const QString &title, const QString &suffix) {
            const QJsonObject c = control(key);
            if (!c["writable"].toBool() || !c["min"].isDouble() || !c["max"].isDouble()) return;
            Bound b{key, new QSpinBox, new QSpinBox, {c["min"].toInt(), c["max"].toInt()}};
            const int row = grid->rowCount();
            grid->addWidget(named(title), row, 0);
            for (int i : {0, 1}) {
                QSpinBox *s = i ? b.high : b.low;
                s->setRange(key == "co" ? -100 : 0, key == "co" ? 100 : 9999); // The service knows what the CPU allows.
                s->setSuffix(suffix);
                s->setValue(b.was[i]);
                s->setMinimumWidth(110);
                s->setAccessibleName(title + (i ? ", highest" : ", lowest"));
                grid->addWidget(s, row, 1 + i);
            }
            bounds.append(b);
        };
        for (const Kind &k : kinds) add(k.key, k.title, k.unit);
        add("co", "Curve Optimizer", "");
        grid->setColumnStretch(0, 1);
        v->addLayout(grid);
        auto *hint = named("", "dim");
        setColor(hint, ui::warning);
        hint->hide();
        v->addWidget(hint);
        auto *buttons = new QDialogButtonBox(QDialogButtonBox::Save | QDialogButtonBox::Cancel);
        v->addWidget(buttons);
        connect(buttons, &QDialogButtonBox::rejected, d, &QDialog::reject);
        connect(buttons, &QDialogButtonBox::accepted, d, [this, d, bounds, hint] {
            QJsonObject wanted;
            for (const Bound &b : bounds) {
                if (b.low->value() > b.high->value()) {
                    hint->setText("The lowest value has to be below the highest.");
                    hint->show();
                    return b.low->setFocus();
                }
                if (b.low->value() != b.was[0] || b.high->value() != b.was[1]) wanted[b.key] = QJsonArray{b.low->value(), b.high->value()};
            }
            d->accept();
            if (!wanted.isEmpty()) admin({{"op", "set_limits"}, {"limits", wanted}});
        });
        d->open();
    }
    void askDelete() {
        const QString name = chosen;
        auto *box = new QMessageBox(QMessageBox::Question, "CPU tuning", "Delete the profile " + name + "?", QMessageBox::Cancel, this);
        box->setTextFormat(Qt::PlainText);
        box->setAttribute(Qt::WA_DeleteOnClose);
        auto *yes = box->addButton("Delete", QMessageBox::DestructiveRole);
        connect(yes, &QPushButton::clicked, this, [this, name] { act({{"op", "delete_profile"}, {"name", name}}); });
        box->open();
    }

protected:
    void showEvent(QShowEvent *) override {
        poll();
        fetchLists();
    }
    bool eventFilter(QObject *o, QEvent *e) override {
        if (e->type() == QEvent::Wheel && !static_cast<QWidget *>(o)->hasFocus()) {
            e->ignore();
            return true;
        }
        return QWidget::eventFilter(o, e);
    }

public:
    TuningPage() {
        setObjectName("page");
        const QString primary = "color:#55dec7;background:#16302f;border-color:#245f5a;";
        // Fusion's own slider handle vanishes on the dark card.
        setStyleSheet("QSlider::groove:horizontal {height:4px;border-radius:2px;background:#242d3a;}"
                      "QSlider::sub-page:horizontal {border-radius:2px;background:#55dec7;}"
                      "QSlider::handle:horizontal {width:14px;margin:-5px 0;border-radius:7px;background:#55dec7;}"
                      "QSlider::handle:horizontal:focus {background:#edf1f7;}"
                      "QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {background:#3d4859;}"
                      "QPushButton:focus, QComboBox:focus {border-color:#55dec7;}"
                      "QPushButton#primary:enabled {" + primary + "}"
                      "QPushButton#primary:enabled:hover, QPushButton#primary:enabled:focus {border-color:#55dec7;}"
                      "QPushButton:checked:disabled, QComboBox:disabled, QSpinBox:disabled {color:#6b7789;}"
                      "QFrame#trial {background:#171d28;border:1px solid #55dec7;border-radius:12px;}"
                      "QLabel:disabled, QCheckBox:disabled {color:#6b7789;}");
        auto *outer = new QVBoxLayout(this);
        outer->setContentsMargins(0, 0, 0, 0);
        outer->setSpacing(12);
        for (Strip *s : {problemLine, noticeLine, errorLine}) {
            plainButton(s->dismiss);
            outer->addWidget(s);
        }
        connect(noticeLine->dismiss, &QPushButton::clicked, this, [this] { act({{"op", "dismiss_notice"}}); });
        connect(errorLine->dismiss, &QPushButton::clicked, this, [this] { errorLine->show({}); });

        // The countdown stays in sight, however far the page is scrolled.
        trialBox->setObjectName("trial");
        auto *t = new QVBoxLayout(trialBox);
        t->setContentsMargins(16, 10, 16, 12);
        t->setSpacing(8);
        auto *row = new QHBoxLayout;
        row->setSpacing(14);
        trialLeft->setMinimumWidth(84);
        row->addWidget(trialLeft);
        auto *texts = new QVBoxLayout;
        texts->setSpacing(2);
        for (QLabel *l : {trialTitle, trialText, trialNote}) texts->addWidget(l);
        row->addLayout(texts, 1);
        row->addWidget(plainButton(keep));
        row->addWidget(plainButton(undo));
        keep->setObjectName("primary");
        keep->setToolTip("Keep these settings until the PC restarts");
        t->addLayout(row);
        t->addWidget(trialMeter);
        trialBox->hide();
        outer->addWidget(trialBox);
        connect(keep, &QPushButton::clicked, this, [this] { act({{"op", "keep"}, {"id", state["trial"].toObject()["id"]}}); });
        connect(undo, &QPushButton::clicked, this, [this] { act({{"op", "revert"}}); });

        auto *body = new QWidget;
        auto *column = new QVBoxLayout(body);
        column->setContentsMargins(0, 0, 0, 0);
        column->setSpacing(12);
        area->setWidget(body);
        area->setWidgetResizable(true);
        area->setFrameShape(QFrame::NoFrame);
        area->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        area->setFocusPolicy(Qt::NoFocus);
        outer->addWidget(area, 1);
        outer->addStretch();

        // Live
        auto *cards = new QHBoxLayout;
        cards->setSpacing(12);
        cards->addWidget(liveCard("Temperature", Temp, "tctl", " °C", ui::orange, 100), 1);
        cards->addWidget(liveCard("Package power", Power, "ppt", " W", ui::blue, 50), 1);
        cards->addWidget(liveCard("Sustained current, TDC", Tdc, "tdc", " A", ui::aqua, 50), 1);
        cards->addWidget(liveCard("Peak current, EDC", Edc, "edc", " A", ui::violet, 50), 1);
        clockCard->body->addWidget(clockKey);
        auto *clocks = new Graph(samples, " MHz", 1000, 0);
        clocks->add(Average, ui::blue, "Average")->add(Fastest, ui::orange, "Fastest core")->setAccessibleName("Clock speed, last 5 minutes");
        clockCard->body->addWidget(clocks, 1);
        clockCard->hide();
        cards->addWidget(clockCard, 2);
        column->addLayout(cards);
        coreRows->setSpacing(6);
        coreCard->body->addLayout(coreRows);
        column->addWidget(coreCard);

        // Limits
        limitCard->head->addWidget(plainButton(limits));
        limits->setStyleSheet("padding:2px 10px;font-size:12px;");
        connect(limits, &QPushButton::clicked, this, [this] { askLimits(); });
        limitCard->body->addWidget(readOnly);
        auto *grid = new QGridLayout;
        grid->setHorizontalSpacing(14);
        grid->setVerticalSpacing(8);
        for (const Kind &kind : kinds) {
            Knob k{&kind, named(kind.title), plain("dim"), new QSlider(Qt::Horizontal), new QSpinBox};
            const int at = grid->rowCount();
            const QString key = kind.key;
            k.spin->setSuffix(kind.unit);
            k.spin->setFixedWidth(110);
            k.spin->setAccessibleName(kind.title);
            k.slider->setAccessibleName(kind.title);
            k.name->setBuddy(k.spin);
            if (key == "fmax") {
                k.spin->setSingleStep(25);
                k.slider->setSingleStep(25);
                k.slider->setPageStep(100);
            }
            calm(k.spin);
            calm(k.slider);
            grid->addWidget(k.name, at, 0);
            grid->addWidget(k.slider, at, 1);
            grid->addWidget(k.spin, at, 2);
            grid->addWidget(k.state, at, 3);
            grid->setRowMinimumHeight(at, 26);
            connect(k.spin, &QSpinBox::valueChanged, this, [this, key](int v) { edit(key, v); });
            connect(k.slider, &QSlider::valueChanged, this, [this, key](int v) { edit(key, v); });
            knobs.append(k);
        }
        grid->setColumnStretch(1, 4);
        grid->setColumnStretch(3, 5);
        limitCard->body->addLayout(grid);
        liveOnly->setText("Tuning is live only and never written to the BIOS. A restart brings the BIOS settings back, unless you set a profile to be applied at start.");
        limitCard->body->addWidget(liveOnly);
        column->addWidget(limitCard);

        // Curve Optimizer
        row = new QHBoxLayout;
        row->setSpacing(14);
        allName->setBuddy(allSpin);
        row->addWidget(allName);
        row->addWidget(allSlider, 4);
        allSpin->setFixedWidth(110);
        allSpin->setAccessibleName("Curve Optimizer of all cores");
        allSlider->setAccessibleName("Curve Optimizer of all cores");
        calm(allSpin);
        calm(allSlider);
        row->addWidget(allSpin);
        row->addWidget(allState, 3);
        equal->setStyleSheet("padding:2px 10px;font-size:12px;");
        row->addWidget(plainButton(equal));
        connect(allSpin, &QSpinBox::valueChanged, this, [this](int v) { editAll(v); });
        connect(allSlider, &QSlider::valueChanged, this, [this](int v) { editAll(v); });
        connect(equal, &QPushButton::clicked, this, [this] { editAll(allSpin->value()); });
        curveCard->body->addLayout(row);
        curveRows->setSpacing(4);
        curveCard->body->addLayout(curveRows);
        auto *about = plain("dim");
        about->setText("Lower means less voltage at the same clock: cooler and often faster, until a core becomes unstable. Test the cores after a change.");
        curveCard->body->addWidget(about);
        column->addWidget(curveCard);

        // Try
        tryCard->body->addWidget(tryText);
        choices(tryTime, {30, 60, 120, 300, 600}, 60);
        for (int i = 0; i < tryTime->count(); i++) tryTime->setItemText(i, "For " + tryTime->itemText(i));
        tryTime->setAccessibleName("How long to try");
        calm(tryTime);
        tryNow->setObjectName("primary");
        tryCard->body->addLayout(line({plainButton(tryNow), tryTime, plainButton(discard)}));
        row = new QHBoxLayout;
        row->setSpacing(10);
        row->addWidget(plainButton(reset));
        row->addWidget(resetText, 1);
        tryCard->body->addLayout(row);
        column->addWidget(tryCard);
        connect(tryNow, &QPushButton::clicked, this, [this] { act({{"op", "try"}, {"settings", changes()}, {"seconds", tryTime->currentData().toInt()}, {"note", ""}}); });
        connect(discard, &QPushButton::clicked, this, [this] {
            edits.clear();
            render();
        });
        connect(reset, &QPushButton::clicked, this, [this] { act({{"op", "revert"}}, [this](const QJsonObject &) { edits.clear(); }); });

        // Profiles
        table(profileTable, {"Name", "Settings", "State"});
        profileTable->setAccessibleName("Profiles");
        profileTable->horizontalHeader()->setSectionResizeMode(What, QHeaderView::Stretch);
        profileTable->setColumnWidth(Name, 170);
        profileTable->setColumnWidth(Stand, 130);
        profileCard->body->addWidget(profileTable);
        profileCard->body->addWidget(profileHint);
        erase->setObjectName("danger");
        row = line({plainButton(load), plainButton(boot), plainButton(erase)});
        saveName->setEditable(true);
        saveName->addItems({"Daily", "Benchmark"});
        saveName->setMinimumWidth(150);
        saveName->lineEdit()->setMaxLength(40);
        saveName->lineEdit()->setStyleSheet("border:0;padding:0;background:transparent;");
        saveName->setInsertPolicy(QComboBox::NoInsert);
        saveName->setAccessibleName("Name to save the values under");
        calm(saveName);
        row->addWidget(named("Save the values above as", "dim"));
        row->addWidget(saveName);
        row->addWidget(plainButton(save));
        profileCard->body->addLayout(row);
        column->addWidget(profileCard);
        connect(profileTable, &QTableWidget::currentCellChanged, this, [this](int at) {
            chosen = profileTable->item(at, Name) ? profileTable->item(at, Name)->text() : QString();
            render();
        });
        connect(profileTable, &QTableWidget::cellDoubleClicked, this, [this] { if (load->isEnabled()) loadProfile(); });
        connect(load, &QPushButton::clicked, this, [this] { loadProfile(); });
        connect(erase, &QPushButton::clicked, this, [this] { askDelete(); });
        connect(boot, &QPushButton::clicked, this, [this] {
            admin({{"op", "set_boot_profile"}, {"name", state["boot_profile"].toString() == chosen ? QJsonValue() : QJsonValue(chosen)}});
        });
        connect(saveName, &QComboBox::currentTextChanged, this, [this] { render(); });
        connect(save, &QPushButton::clicked, this, [this] {
            const QString name = saveName->currentText().trimmed();
            act({{"op", "save_profile"}, {"name", name}, {"settings", everything()}, {"note", ""}}, [this, name](const QJsonObject &) { chosen = name; });
        });

        // Stability test and AI
        auto *pair = new QHBoxLayout;
        pair->setSpacing(12);
        for (QPushButton *b : {everyCore, noCore}) {
            plainButton(b)->setStyleSheet("padding:2px 10px;font-size:12px;");
            testCard->head->addWidget(b);
            connect(b, &QPushButton::clicked, this, [this, b] {
                for (const CoreKnob &k : coreKnobs) {
                    QSignalBlocker quiet(k.pick);
                    k.pick->setChecked(b == everyCore);
                }
                render();
            });
        }
        pickRows->setSpacing(6);
        testCard->body->addLayout(pickRows);
        choices(testTime, {10, 30, 60, 300, 600, 3600}, 60, " a core");
        testTime->setAccessibleName("Time for each core");
        for (auto [title, id] : {std::pair("Mixed load", "mixed"), std::pair("Integer", "integer"), std::pair("Floating point", "fp"), std::pair("Cache", "cache"), std::pair("Memory", "memory"),
                                 std::pair("Changing load", "transient")})
            workload->addItem(title, id);
        workload->setAccessibleName("Workload");
        calm(testTime);
        calm(workload);
        testCard->body->addLayout(line({testTime, workload, plainButton(testNow), plainButton(stopTest)}));
        testCard->body->addWidget(testMeter);
        testCard->body->addWidget(testText);
        testCard->body->addStretch();
        pair->addWidget(testCard, 1);
        connect(testTime, &QComboBox::currentIndexChanged, this, [this] { render(); });
        connect(testNow, &QPushButton::clicked, this, [this] {
            QJsonArray picked;
            for (const CoreKnob &k : coreKnobs)
                if (k.pick->isChecked()) picked << k.core;
            act({{"op", "test"}, {"cores", picked}, {"seconds", testTime->currentData().toInt()}, {"workload", workload->currentData().toString()}});
        });
        connect(stopTest, &QPushButton::clicked, this, [this] { act({{"op", "stop_test"}}); });

        for (int minutes : {30, 60, 120, 240, 480}) aiTime->addItem("For " + duration(minutes * 60), minutes);
        aiTime->setCurrentIndex(1);
        aiTime->setAccessibleName("How long AI may tune");
        calm(aiTime);
        aiCard->body->addLayout(line({allowAi, aiTime, aiState}));
        auto *rules = plain("dim");
        rules->setText("AI can always read. When allowed, it can also run trials and tests and save drafts. It cannot keep a setting, change the safety limits or choose what is applied at start.");
        aiCard->body->addWidget(rules);
        aiCard->body->addSpacing(4);
        aiCard->body->addWidget(named("Connect Claude Code by running this once in a terminal:", "dim"));
        auto *command = plain();
        command->setText(connectAi);
        command->setTextInteractionFlags(Qt::TextSelectableByMouse | Qt::TextSelectableByKeyboard);
        command->setAccessibleName("Command that connects Claude Code");
        command->setStyleSheet("background:#0d1219;border-radius:8px;padding:8px 10px;font-family:monospace;font-size:12px;");
        aiCard->body->addWidget(command);
        aiCard->body->addLayout(line({plainButton(copy)}));
        aiCard->body->addStretch();
        pair->addWidget(aiCard, 1);
        column->addLayout(pair);
        connect(copy, &QPushButton::clicked, this, [this] {
            QGuiApplication::clipboard()->setText(connectAi);
            copy->setText("Copied");
            QTimer::singleShot(2000, copy, [this] { copy->setText("Copy command"); });
        });
        auto allow = [this] { act({{"op", "allow_ai"}, {"minutes", allowAi->isChecked() ? aiTime->currentData().toInt() : 0}}); };
        connect(allowAi, &QCheckBox::clicked, this, allow);
        connect(aiTime, &QComboBox::activated, this, [this, allow] { if (allowAi->isChecked()) allow(); });

        // Change log
        table(log, {"When", "Who", "What happened"});
        log->setAccessibleName("Change log");
        log->setSelectionMode(QAbstractItemView::NoSelection);
        log->horizontalHeader()->setStretchLastSection(true);
        log->setColumnWidth(0, 130);
        log->setColumnWidth(1, 80);
        logCard->aside->setText("newest first");
        logCard->body->addWidget(log);
        column->addWidget(logCard);
        column->addStretch();

        render();
        auto *timer = new QTimer(this);
        connect(timer, &QTimer::timeout, this, [this] {
            if (!isVisible() || window()->isMinimized()) return;
            poll();
            if (++sinceLists >= 5) fetchLists();
        });
        timer->start(1000);
        auto *tick = new QTimer(this);
        connect(tick, &QTimer::timeout, this, [this] { if (isVisible() && trialBox->isVisible()) renderTrial(); });
        tick->start(250);
    }
    ~TuningPage() override {
        for (QLocalSocket *s : findChildren<QLocalSocket *>()) s->disconnect();
        for (QProcess *p : findChildren<QProcess *>()) { // pkexec runs as root and cannot be stopped from here. Do not wait for it.
            p->disconnect();
            p->setParent(nullptr);
        }
    }
};

static QString folder;

static bool amd() {
    static const bool is = [] {
        QFile f("/proc/cpuinfo");
        return f.open(QIODevice::ReadOnly) && f.read(4096).contains("AuthenticAMD");
    }();
    return is;
}
static QString problem() {
    if (qEnvironmentVariableIsSet("TUNING_SOCKET")) return {}; // Tests
    if (!QFile::exists(unit)) return "Not set up yet. The CPU runs as the BIOS started it.";
    if (!QFile::exists(socketPath())) return "The service is not running. See: systemctl status cachy-cpu-tuning";
    for (const char *part : {"", "-mcp"}) { // The service and the MCP server
        QFile installed(QString(program) + part), ours(folder + "/cachy-cpu-tuning" + part);
        if (ours.open(QIODevice::ReadOnly) && (!installed.open(QIODevice::ReadOnly) || installed.readAll() != ours.readAll()))
            return "The service is from another version of this plugin. Set it up again to update it.";
    }
    return {};
}

static const PulsePlugin plugin = {PULSE_PLUGIN_VERSION, "cpu-tuning", "CPU tuning", amd, problem, []() -> QWidget * { return new TuningPage; }};

extern "C" Q_DECL_EXPORT const PulsePlugin *cachy_pulse_plugin(const char *own) {
    folder = QFile::decodeName(own);
    return &plugin;
}
