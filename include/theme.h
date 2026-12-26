#pragma once
// Colours, text formatting and the stylesheet shared by every page.
#include <QColor>
#include <QString>
#include <QStringList>
#include <algorithm>
#include <cmath>

namespace ui {
// Surfaces and inks.
const QColor page("#0d1219"), surface("#171d28"), raised("#1f2734"), track("#242d3a"), grid("#262f3d"),
    axis("#3d4859"), ink("#edf1f7"), ink2("#9aa7b8"), ink3("#6b7789"), accent("#55dec7");
// Series colours in their fixed order. Adjacent slots stay distinguishable under the common
// colour vision deficiencies on the card surface, so multi-series plots take them in sequence.
const QColor blue("#338ced"), orange("#e76624"), aqua("#00a888"), yellow("#d28e05"), magenta("#e24d8b"),
    green("#0aac23"), violet("#9887ef"), red("#eb6263");
// Status colours are reserved for state and always appear with an icon and a label.
const QColor good("#0aac23"), warning("#fbb315"), serious("#f18a59"), critical("#dc3c3d");

inline QString hex(const QColor& c) {
	return c.name();
}
inline QString num(double v, int digits = 1) {
	return v < 0 || std::isnan(v) ? QString("–") : QString::number(v, 'f', digits);
}
inline QString fmt(double v, const QString& unit = "", int digits = 1) {
	return v < 0 || std::isnan(v) ? QString("–") : QString::number(v, 'f', digits) + unit;
}
inline QString bytes(double b, const QString& suffix = "") {
	static const char* units[] = {" B", " KiB", " MiB", " GiB", " TiB"};
	if (b < 0 || std::isnan(b))
		return "–";
	int k = 0;
	while (b >= 1024 && k < 4) {
		b /= 1024;
		k++;
	}
	return QString::number(b, 'f', k && b < 100 ? 1 : 0) + units[k] + suffix;
}
inline QString rate(double b) {
	return bytes(b, "/s");
}
inline QString mib(double m) {
	return m < 0 ? QString("–") : bytes(m * 1048576);
}
inline QString gib(double g, int digits = 1) {
	return fmt(g, " GiB", digits);
}
inline QString span(double seconds) {
	long long s = (long long)seconds;
	if (s < 60)
		return QString("%1 s").arg(s);
	if (s < 3600)
		return QString("%1 min %2 s").arg(s / 60).arg(s % 60);
	if (s < 86400)
		return QString("%1 h %2 min").arg(s / 3600).arg(s / 60 % 60);
	return QString("%1 d %2 h").arg(s / 86400).arg(s / 3600 % 24);
}
// Dim secondary text inside a rich text label.
inline QString dim(const QString& text) {
	return QString("<span style='color:%1'>%2</span>").arg(hex(ink2), text);
}
// Colour swatch that identifies a series beside its name.
inline QString swatch(const QColor& c) {
	return QString("<span style='color:%1'>■</span>").arg(hex(c));
}
// A hero value with a smaller unit.
inline QString hero(const QString& value, const QString& unit) {
	return QString("%1<span style='font-size:15px;font-weight:400;color:%2'> %3</span>")
	    .arg(value, hex(ink2), unit);
}
enum Level { Fine, Warn, Hot };
inline Level heat(double value, double warn, double hot) {
	return value >= hot ? Hot : value >= warn ? Warn : Fine;
}
// Status never rides on colour alone. Each level has its own glyph and word.
inline QString badge(Level level, const QString& fine = "") {
	if (level == Fine)
		return fine.isEmpty() ? QString() : QString("<span style='color:%1'>● %2</span>").arg(hex(good), fine);
	return QString("<span style='color:%1'>%2</span>")
	    .arg(hex(level == Hot ? critical : warning), level == Hot ? "▲ Critical" : "▲ High");
}
// One hue from the card surface up to a light tint for magnitude such as per-core load.
inline QColor ramp(double t) {
	static const QColor stops[] = {track, QColor("#17406f"), QColor("#2370cd"), QColor("#519ced"),
	                               QColor("#b6d5f8")};
	t = std::isnan(t) ? 0 : std::fmin(1, std::fmax(0, t)) * 4;
	int i = std::min(3, int(t));
	double f = t - i;
	const QColor &a = stops[i], &b = stops[i + 1];
	return QColor(int(a.red() + (b.red() - a.red()) * f), int(a.green() + (b.green() - a.green()) * f),
	              int(a.blue() + (b.blue() - a.blue()) * f));
}
inline const char* stylesheet = R"(
 QWidget {color:#edf1f7;font-size:13px;}
 QWidget#window, QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget {background:#0d1219;}
 QFrame#card {background:#171d28;border-radius:12px;}
 QLabel#brand {font-size:20px;font-weight:700;}
 QLabel#cardTitle {font-size:13px;font-weight:600;color:#c9d3e0;}
 QLabel#hero {font-size:28px;font-weight:600;}
 QLabel#tile {font-size:18px;font-weight:600;}
 QLabel#dim, QCheckBox#dim {color:#9aa7b8;font-size:12px;}
 QLabel#heading {font-size:17px;font-weight:600;}
 QPushButton,QComboBox,QLineEdit {border:1px solid #2c3747;border-radius:8px;
   padding:6px 12px;background:#171d28;}
 QPushButton:hover,QComboBox:hover,QLineEdit:focus {border-color:#55dec7;}
 QPushButton:disabled {color:#6b7789;border-color:#222b38;}
 QPushButton:checked {color:#55dec7;background:#16302f;border-color:#245f5a;}
 QPushButton#nav {text-align:left;border:0;border-radius:8px;padding:9px 12px;background:transparent;
   color:#9aa7b8;font-size:14px;}
 QPushButton#nav:hover {background:#151b25;color:#edf1f7;}
 QPushButton#nav:checked {background:#16302f;color:#55dec7;font-weight:600;}
 QPushButton#add {border:0;background:transparent;color:#9aa7b8;padding:7px 10px;}
 QPushButton#add:hover {color:#edf1f7;background:#151b25;}
 QTabWidget::pane {border:0;}
 QRadioButton::indicator {width:12px;height:12px;border-radius:7px;border:1px solid #6b7789;background:#171d28;}
 QRadioButton::indicator:hover {border-color:#55dec7;}
 QRadioButton::indicator:checked {border:4px solid #55dec7;width:6px;height:6px;background:#0d1219;}
 QTabBar {background:transparent;}
 QTabBar::tab {background:transparent;border:0;border-bottom:2px solid transparent;padding:7px 14px;margin-right:4px;font-size:14px;}
 QTabBar::tab:hover {background:#151b25;}
 QTabBar::tab:selected {border-bottom-color:#55dec7;font-weight:600;}
 QPushButton#danger:hover {border-color:#dc3c3d;color:#ff9c9d;}
 QComboBox QAbstractItemView {background:#171d28;selection-background-color:#28505a;border:1px solid #2c3747;}
 QComboBox::drop-down {border:0;width:22px;}
 QToolTip {background:#1f2734;color:#edf1f7;border:1px solid #3d4859;padding:4px;}
 QMenu {background:#1f2734;border:1px solid #3d4859;padding:4px;}
 QMenu::item {padding:6px 22px;border-radius:5px;}
 QMenu::item:selected {background:#28505a;}
 QMenu::item:disabled {color:#6b7789;}
 QMenu::separator {height:1px;background:#3d4859;margin:4px 8px;}
 QTableView, QTableWidget {background:#171d28;alternate-background-color:#1a212d;border:0;
   selection-background-color:#254c53;selection-color:#edf1f7;gridline-color:#262f3d;}
 QHeaderView::section {background:#171d28;color:#9aa7b8;border:0;border-bottom:1px solid #2c3747;
   padding:6px;font-weight:600;}
 QTableCornerButton::section {background:#171d28;border:0;}
 QScrollBar:vertical {background:transparent;width:11px;margin:0;}
 QScrollBar::handle:vertical {background:#3d4859;min-height:28px;border-radius:5px;}
 QScrollBar::handle:vertical:hover {background:#55dec7;}
 QScrollBar:horizontal {background:transparent;height:11px;margin:0;}
 QScrollBar::handle:horizontal {background:#3d4859;min-width:28px;border-radius:5px;}
 QScrollBar::add-line, QScrollBar::sub-line {width:0;height:0;}
 QScrollBar::add-page, QScrollBar::sub-page {background:none;}
 QMessageBox, QDialog {background:#171d28;}
 )";
} // namespace ui
