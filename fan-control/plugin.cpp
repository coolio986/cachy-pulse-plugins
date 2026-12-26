// Fan control page for Cachy Pulse. Talks to the cachy-fan-control service; never touches hardware.
#include "plugin-api.h"
#include "theme.h"
#include <QLocalSocket>
#include <QtWidgets>
#include <cmath>
#include <functional>

static QString socketPath() {
    return qEnvironmentVariable("FAN_SOCKET", "/run/cachy-fan-control/socket");
}

static QLabel *named(const QString &text, const char *name) {
    auto *l = new QLabel(text);
    l->setObjectName(name);
    return l;
}

class CurveEditor : public QWidget {
public:
    QVector<QPointF> points;
    double temperature = NAN;
    int minimum = 30;
    int dragging = -1;
    std::function<void()> changed;

    CurveEditor() {
        setMinimumSize(460, 140);
        setAccessibleName("Fan speed by CPU temperature");
    }

protected:
    static constexpr double T0 = 20, T1 = 95;
    QRectF area() const { return QRectF(rect()).adjusted(44, 10, -14, -26); }
    QPointF toScreen(QPointF p) const {
        QRectF a = area();
        return {a.left() + (p.x() - T0) / (T1 - T0) * a.width(), a.bottom() - p.y() / 100 * a.height()};
    }
    void paintEvent(QPaintEvent *) override {
        QPainter g(this);
        g.setRenderHint(QPainter::Antialiasing);
        QRectF a = area();
        const QColor text = isEnabled() ? ui::ink2 : ui::ink3, grid = ui::grid;
        const QColor line = isEnabled() ? ui::accent : ui::ink3;
        for (int d = 0; d <= 100; d += 25) {
            double y = toScreen({T0, double(d)}).y();
            g.setPen(grid);
            g.drawLine(QPointF(a.left(), y), QPointF(a.right(), y));
            g.setPen(text);
            g.drawText(QRectF(0, y - 10, 38, 20), Qt::AlignRight | Qt::AlignVCenter, QString("%1 %").arg(d));
        }
        for (int t = 20; t <= 90; t += 10) {
            double x = toScreen({double(t), 0}).x();
            g.setPen(grid);
            g.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()));
            g.setPen(text);
            g.drawText(QRectF(x - 25, a.bottom() + 4, 50, 20), Qt::AlignCenter, QString("%1 °C").arg(t));
        }
        if (points.isEmpty()) return;
        QPolygonF path;
        path << toScreen({T0, points.first().y()});
        for (QPointF p : points) path << toScreen(p);
        path << toScreen({T1, points.last().y()});
        g.setPen(QPen(line, 2));
        g.drawPolyline(path);
        g.setBrush(line);
        for (QPointF p : points) g.drawEllipse(toScreen(p), 6, 6);
        if (!std::isnan(temperature)) {
            double x = toScreen({qBound(T0, temperature, T1), 0}).x();
            g.setPen(QPen(text, 1, Qt::DashLine));
            g.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()));
        }
    }
    void mousePressEvent(QMouseEvent *e) override {
        for (int i = 0; i < points.size(); i++)
            if (QLineF(toScreen(points[i]), e->position()).length() < 14) dragging = i;
    }
    void mouseMoveEvent(QMouseEvent *e) override {
        if (dragging < 0) return;
        QRectF a = area();
        int i = dragging;
        double t = std::round(T0 + (e->position().x() - a.left()) / a.width() * (T1 - T0));
        double d = std::round((a.bottom() - e->position().y()) / a.height() * 100);
        double tLow = i ? points[i - 1].x() + 1 : T0, dLow = i ? points[i - 1].y() : minimum;
        bool last = i == points.size() - 1;
        double tHigh = last ? T1 : points[i + 1].x() - 1, dHigh = last ? 100 : points[i + 1].y();
        points[i] = {qBound(tLow, t, tHigh), qBound(dLow, d, dHigh)};
        setToolTip(QString("%1 °C: %2 %").arg(points[i].x()).arg(points[i].y()));
        update();
    }
    void mouseReleaseEvent(QMouseEvent *) override {
        if (dragging < 0) return;
        dragging = -1;
        if (changed) changed();
    }
};

class FanPage : public QWidget {
    enum { Name, Speed, Drive, Control, Columns };
    QTableWidget *table = new QTableWidget(0, Columns);
    QLabel *cpu = named("", "dim"), *title = named("", "cardTitle"), *message = new QLabel, *value = new QLabel;
    QRadioButton *automatic = new QRadioButton("BIOS control");
    QRadioButton *fixed = new QRadioButton("Fixed speed");
    QRadioButton *curved = new QRadioButton("Follow CPU temperature");
    QSlider *slider = new QSlider(Qt::Horizontal);
    CurveEditor *curve = new CurveEditor;
    QTimer send;
    QList<QWidget *> controls;
    QJsonArray headers;
    int chosen = 0;    // Header shown below the table
    int pending = 0;   // Settings sent but not yet answered

    void request(const QJsonObject &body) {
        bool setting = body["cmd"] == "set";
        if (setting) pending++;
        auto *s = new QLocalSocket(this);
        auto finish = [=, this](const QByteArray &line) {
            if (s->property("done").toBool()) return;
            s->setProperty("done", true);
            if (setting) pending--;
            s->deleteLater();
            if (line.isEmpty()) offline();
            else apply(QJsonDocument::fromJson(line).object());
        };
        connect(s, &QLocalSocket::connected, s, [=] {
            s->write(QJsonDocument(body).toJson(QJsonDocument::Compact) + "\n");
        });
        connect(s, &QLocalSocket::readyRead, s, [=] { if (s->canReadLine()) finish(s->readLine()); });
        connect(s, &QLocalSocket::errorOccurred, s, [=] { finish(s->canReadLine() ? s->readLine() : QByteArray()); });
        QTimer::singleShot(4000, s, [=] { finish({}); });
        s->connectToServer(socketPath());
    }
    void enable(bool on) { for (QWidget *w : controls) w->setEnabled(on); }
    void offline() {
        enable(false);
        message->setText("The fan control service is not answering. Check it with: systemctl status cachy-fan-control");
    }
    QJsonObject current() const {
        for (const QJsonValue &h : headers)
            if (h["header"].toInt() == chosen) return h.toObject();
        return {};
    }
    void apply(const QJsonObject &s) {
        if (s.contains("refused")) {
            message->setText("Not applied: " + s["refused"].toString());
            return;
        }
        const QString error = s["error"].toString();
        enable(error.isEmpty());
        const double temp = s["temperature"].toDouble(NAN);
        cpu->setText("CPU " + ui::fmt(temp, " °C"));
        curve->temperature = temp;
        curve->update();
        slider->blockSignals(true);
        slider->setMinimum(s["min_duty"].toInt(30));
        slider->blockSignals(false);
        curve->minimum = slider->minimum();
        if (!error.isEmpty()) {
            message->setText("Error: " + error);
            return;
        }
        headers = s["headers"].toArray();
        fill();
        QStringList notes;
        for (const QJsonValue &h : headers)
            if (!h["notice"].toString().isEmpty()) notes << h["label"].toString() + " " + h["notice"].toString() + ".";
        message->setText(notes.join("\n"));
        // Leave the controls alone while the user is changing them.
        if (!pending && !send.isActive() && !slider->isSliderDown() && curve->dragging < 0) load();
    }
    void fill() {
        QSignalBlocker quiet(table);
        table->setRowCount(headers.size());
        int first = -1, row = 0;
        for (const QJsonValue &h : headers) {
            const int rpm = h["rpm"].toInt(), n = h["header"].toInt();
            const QString mode = h["mode"].toString();
            const QString text[Columns] = {h["label"].toString(), rpm ? QString("%1 RPM").arg(rpm) : QString("0 RPM"), QString("%1 %").arg(h["duty"].toInt()),
                                           mode == "fixed" ? QString("Fixed %1 %").arg(h["set_duty"].toInt()) : mode == "curve" ? "CPU temperature" : "BIOS"};
            for (int c = 0; c < Columns; c++) {
                if (!table->item(row, c)) {
                    table->setItem(row, c, new QTableWidgetItem);
                    table->item(row, c)->setTextAlignment(Qt::AlignVCenter | (c == Speed || c == Drive ? Qt::AlignRight : Qt::AlignLeft));
                }
                table->item(row, c)->setText(text[c]);
                table->item(row, c)->setForeground(rpm || mode != "auto" ? ui::ink : ui::ink3); // Nothing seems to be connected
                table->item(row, c)->setToolTip(rpm ? "" : "Nothing connected, or a fan that does not report its speed");
            }
            table->item(row, Name)->setData(Qt::UserRole, n);
            // Start with what is already controlled, else a header with something on it.
            if (first < 0 || (mode != "auto" && headers.at(first)["mode"].toString() == "auto") || (rpm && !headers.at(first)["rpm"].toInt() && headers.at(first)["mode"].toString() == "auto"))
                first = row;
            row++;
        }
        if (!chosen && first >= 0) {
            chosen = headers.at(first)["header"].toInt();
            table->selectRow(first);
        }
        table->setFixedHeight(table->horizontalHeader()->sizeHint().height() + table->rowCount() * table->verticalHeader()->defaultSectionSize() + 4);
    }
    // Show the settings of the chosen header.
    void load() {
        const QJsonObject h = current();
        if (h.isEmpty()) return;
        title->setText(h["label"].toString());
        const QString mode = h["mode"].toString();
        (mode == "fixed" ? fixed : mode == "curve" ? curved : automatic)->setChecked(true);
        QSignalBlocker quiet(slider);
        slider->setValue(h["set_duty"].toInt());
        value->setText(QString("%1 %").arg(slider->value()));
        curve->points.clear();
        for (const QJsonValue &p : h["curve"].toArray()) curve->points << QPointF(p[0].toDouble(), p[1].toDouble());
        showMode();
    }
    void showMode() {
        slider->setEnabled(fixed->isChecked() && fixed->isEnabled());
        value->setEnabled(slider->isEnabled());
        curve->setEnabled(curved->isChecked() && curved->isEnabled());
        curve->update();
    }
    void push() {
        QJsonArray points;
        for (QPointF p : curve->points) points << QJsonArray{p.x(), p.y()};
        request({{"cmd", "set"}, {"header", chosen}, {"mode", fixed->isChecked() ? "fixed" : curved->isChecked() ? "curve" : "auto"},
                 {"duty", slider->value()}, {"curve", points}});
    }
    static QFrame *card(QLabel *left, QLabel *right, QVBoxLayout *&body) {
        auto *f = new QFrame;
        f->setObjectName("card");
        body = new QVBoxLayout(f);
        body->setContentsMargins(16, 12, 16, 14);
        body->setSpacing(10);
        auto *row = new QHBoxLayout;
        row->addWidget(left);
        row->addStretch();
        if (right) row->addWidget(right);
        body->addLayout(row);
        return f;
    }

protected:
    void showEvent(QShowEvent *) override { request({{"cmd", "status"}}); }

public:
    FanPage() {
        setObjectName("page");
        // Fusion's own slider handle vanishes on the dark card.
        setStyleSheet("QSlider::groove:horizontal {height:4px;border-radius:2px;background:#242d3a;}"
                      "QSlider::sub-page:horizontal {border-radius:2px;background:#55dec7;}"
                      "QSlider::handle:horizontal {width:14px;margin:-5px 0;border-radius:7px;background:#55dec7;}"
                      "QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {background:#3d4859;}"
                      "QLabel:disabled, QRadioButton:disabled {color:#6b7789;}");
        auto *outer = new QVBoxLayout(this);
        outer->setContentsMargins(0, 0, 0, 0);
        outer->setSpacing(12);
        QVBoxLayout *v;
        outer->addWidget(card(named("Fan headers", "cardTitle"), cpu, v));
        table->setHorizontalHeaderLabels({"Header", "Speed", "Drive", "Controlled by"});
        table->verticalHeader()->hide();
        table->verticalHeader()->setDefaultSectionSize(24);
        table->setShowGrid(false);
        table->setEditTriggers(QAbstractItemView::NoEditTriggers);
        table->setSelectionBehavior(QAbstractItemView::SelectRows);
        table->setSelectionMode(QAbstractItemView::SingleSelection);
        table->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        table->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
        for (int c = 0; c < Columns; c++)
            table->horizontalHeaderItem(c)->setTextAlignment(Qt::AlignVCenter | (c == Speed || c == Drive ? Qt::AlignRight : Qt::AlignLeft));
        v->addWidget(table);
        message->setWordWrap(true);
        message->setTextFormat(Qt::PlainText);
        message->setStyleSheet("color:" + ui::hex(ui::warning));
        message->setMinimumHeight(message->fontMetrics().height() + 2);
        v->addWidget(message);

        outer->addWidget(card(title, nullptr, v), 1);
        v->addWidget(automatic);
        auto *row = new QHBoxLayout;
        row->addWidget(fixed);
        slider->setRange(30, 100);
        slider->setAccessibleName("Fixed speed");
        value->setMinimumWidth(value->fontMetrics().horizontalAdvance("100 %") + 4);
        row->addSpacing(12);
        row->addWidget(slider, 1);
        row->addWidget(value);
        v->addLayout(row);
        v->addWidget(curved);
        v->addWidget(curve, 1);
        auto *note = named("The pump of an all-in-one cooler is on one of these headers too. If the cooler has a single cable, its header also drives the radiator fans. "
                           "Every header set here goes to 100 % by itself if the CPU reaches 92 °C.", "dim");
        note->setWordWrap(true);
        v->addWidget(note);
        controls = {automatic, fixed, curved, slider, value, curve};
        enable(false);

        send.setSingleShot(true);
        send.setInterval(200);
        connect(&send, &QTimer::timeout, this, [this] { push(); });
        connect(table, &QTableWidget::currentCellChanged, this, [this](int at) {
            if (!table->item(at, Name)) return;
            if (send.isActive()) { // Save the last change to the header it was made for.
                send.stop();
                push();
            }
            chosen = table->item(at, Name)->data(Qt::UserRole).toInt();
            load();
        });
        for (QRadioButton *b : {automatic, fixed, curved})
            connect(b, &QRadioButton::clicked, this, [this] { showMode(); send.start(); });
        connect(slider, &QSlider::valueChanged, this, [this](int n) {
            value->setText(QString("%1 %").arg(n));
            send.start();
        });
        curve->changed = [this] { send.start(); };
        auto *poll = new QTimer(this);
        connect(poll, &QTimer::timeout, this, [this] { if (isVisible()) request({{"cmd", "status"}}); });
        poll->start(1000);
    }
};

static const char unit[] = "/etc/systemd/system/cachy-fan-control.service", earlier[] = "/etc/systemd/system/pump-control.service";
static QString folder;

static QString problem() {
    if (qEnvironmentVariableIsSet("FAN_SOCKET")) return {}; // test.py
    if (QFile::exists(earlier)) return "The earlier Pump plugin is still set up. Set this one up to replace it and keep its settings.";
    if (!QFile::exists(unit)) return "Not set up yet. The BIOS controls the fans.";
    if (!QFile::exists(socketPath())) return "The service is not running. See: systemctl status cachy-fan-control";
    QFile installed("/usr/local/bin/cachy-fan-control"), ours(folder + "/cachy-fan-control");
    if (ours.open(QIODevice::ReadOnly) && (!installed.open(QIODevice::ReadOnly) || installed.readAll() != ours.readAll()))
        return "The service is from another version of this plugin. Set it up again to update it.";
    return {};
}

static const PulsePlugin plugin = {
    PULSE_PLUGIN_VERSION, "fan-control", "Fan control",
    [] { return QFile::exists(socketPath()) || QFile::exists(unit); }, problem,
    []() -> QWidget * { return new FanPage; }};

extern "C" Q_DECL_EXPORT const PulsePlugin *cachy_pulse_plugin(const char *own) {
    folder = QFile::decodeName(own);
    return &plugin;
}
