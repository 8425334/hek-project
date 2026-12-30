pragma Singleton
import QtQuick
import Hek.Bridge 1.0

QtObject {
    id: root

    readonly property string mode: ThemeBridge.mode
    readonly property string designTheme: ThemeBridge.designTheme
    readonly property var availableDesignThemes: ThemeBridge.availableDesignThemes
    readonly property var palette: ThemeBridge.palette
    readonly property var typography: ThemeBridge.typography
    readonly property var shape: ThemeBridge.shape
    readonly property var space: ThemeBridge.space
    readonly property var elevation: ThemeBridge.elevation
    readonly property var motion: ThemeBridge.motion
    readonly property real scale: ThemeBridge.scale
    readonly property string fontFamily: FontBridge.family

    function color(name) {
        if (palette && palette[name] !== undefined)
            return palette[name]
        return palette ? palette["on_surface"] : "transparent"
    }

    function role(roleName) {
        if (typography && typography[roleName] !== undefined)
            return typography[roleName]
        return typography ? typography["body_medium"] : null
    }

    function fontSize(roleName) {
        var entry = role(roleName)
        return entry ? entry.size : 14
    }

    function lineHeight(roleName) {
        var entry = role(roleName)
        return entry ? entry.lineHeight : 20
    }

    function fontWeight(roleName) {
        var entry = role(roleName)
        return entry ? entry.weight : 400
    }

    function radius(name) {
        if (shape && shape[name] !== undefined)
            return shape[name]
        return 0
    }

    function elevationValue(level) {
        if (elevation && elevation[String(level)] !== undefined)
            return elevation[String(level)]
        return [0, 0, 0]
    }

    function duration(name) {
        if (motion && motion[name] !== undefined)
            return motion[name]
        return 0
    }

    function applyMode(value) {
        return ThemeBridge.applyMode(value)
    }

    function setDesignTheme(value) {
        return ThemeBridge.setDesignTheme(value)
    }

    function setLanguage(value) {
        return I18nBridge.setLanguage(value)
    }

    function changeLanguage(value) {
        return I18nBridge.setLanguage(value)
    }
}
