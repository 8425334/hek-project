pragma Singleton
import QtQuick
import Hek.Bridge 1.0

QtObject {
    function t(key, args) {
        // Reading revision registers a QML dependency so bindings re-evaluate
        // whenever the language changes.
        var revision = I18nBridge.revision
        if (revision < 0)
            return ""
        return I18nBridge.t(key, args)
    }
}
