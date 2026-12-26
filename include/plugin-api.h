#pragma once
// What a plugin and Cachy Pulse know of each other. Plugins live in their own repository, which carries a copy of this
// file: https://github.com/coolio986/cachy-pulse-plugins
//
// A plugin is a folder named after its id, with plugin.so, plugin.json and, if it needs system parts, install.sh.
// Build it against Qt 6.4 or older and use only public Qt API: Qt then keeps it working with every later Qt 6.
#include <QString>
class QWidget;

struct PulsePlugin {
	int version;            // PULSE_PLUGIN_VERSION when it was built
	const char* id;         // Lower case letters, digits and dashes
	const char* title;      // Name in the navigation
	bool (*available)();    // Whether to offer the page. Asked often, so keep it cheap.
	QString (*problem)();   // What running install.sh would fix, or empty when all is well
	QWidget* (*create)();   // The page. It fetches its own readings while visible.
};
// Raise it whenever this file changes in a way that breaks plugins built before.
#define PULSE_PLUGIN_VERSION 3
// Every plugin.so exports this function. It gets the plugin's own folder.
extern "C" typedef const PulsePlugin* (*PulsePluginEntry)(const char* folder);
#define PULSE_PLUGIN_ENTRY "cachy_pulse_plugin"
