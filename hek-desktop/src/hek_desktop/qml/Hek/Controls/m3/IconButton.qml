import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

FocusScope {
    id: root
    property string iconText: ""
    property string tooltip: ""
    property string accessibleName: tooltip
    property bool enabled: true
    signal clicked()

    implicitWidth: Theme.fontSize("title_large") + Theme.space["xl"] * 2
    implicitHeight: implicitWidth
    opacity: enabled ? 1.0 : 0.38
    activeFocusOnTab: enabled
    Material.roundedScale: Material.FullScale
    Material.elevation: 0
    Accessible.role: Accessible.Button
    Accessible.name: accessibleName

    Keys.onReturnPressed: if (enabled) root.clicked()
    Keys.onEnterPressed: if (enabled) root.clicked()
    Keys.onSpacePressed: if (enabled) root.clicked()

    Rectangle {
        id: background
        anchors.fill: parent
        radius: width / 2
        color: mouseArea.pressed
            ? Theme.color("surface_container_highest")
            : (mouseArea.containsMouse ? Theme.color("surface_container_high")
               : Theme.color("surface_container_low"))
        border.width: root.activeFocus ? 2 : 1
        border.color: root.activeFocus ? Theme.color("primary") : Theme.color("outline_variant")
    }

    Text {
        anchors.centerIn: parent
        text: root.iconText
        font.family: "Material Icons"
        font.pixelSize: Theme.fontSize("title_large")
        color: Theme.color("on_surface_variant")
    }

    MouseArea {
        id: mouseArea
        anchors.fill: parent
        enabled: root.enabled
        hoverEnabled: true
        cursorShape: root.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: {
            root.forceActiveFocus()
            root.clicked()
        }
    }

    Rectangle {
        visible: root.tooltip.length > 0 && mouseArea.containsMouse
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.top
        anchors.bottomMargin: Theme.space["xs"]
        width: tooltipText.implicitWidth + Theme.space["md"]
        height: tooltipText.implicitHeight + Theme.space["sm"]
        radius: Theme.radius("small")
        color: Theme.color("inverse_surface")
        z: 10

        Text {
            id: tooltipText
            anchors.centerIn: parent
            text: root.tooltip
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSize("body_small")
            color: Theme.color("inverse_on_surface")
        }
    }
}
