import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

Item {
    id: root
    property real value: 0.0
    property bool indeterminate: false
    property bool showLabel: false

    implicitWidth: Theme.fontSize("body_medium") * 12
    implicitHeight: bar.height + (showLabel ? labelText.implicitHeight + Theme.space["xs"] : 0)
    Material.roundedScale: Material.SmallScale
    Material.elevation: 0
    Accessible.role: Accessible.ProgressBar
    Accessible.name: showLabel ? labelText.text : ""

    Rectangle {
        id: bar
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        height: Theme.space["sm"] / 2 + 2
        radius: height / 2
        color: Theme.color("surface_container_highest")

        Rectangle {
            id: fill
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            radius: parent.radius
            color: Theme.color("primary")
            width: root.indeterminate
                ? parent.width * 0.35
                : parent.width * Math.max(0.0, Math.min(1.0, root.value))
            x: root.indeterminate ? parent.width * 0.3 : 0
        }
    }

    Text {
        id: labelText
        visible: root.showLabel
        anchors.left: parent.left
        anchors.top: bar.bottom
        anchors.topMargin: Theme.space["xs"]
        text: root.indeterminate ? "..." : Math.round(Math.max(0.0, Math.min(1.0, root.value)) * 100) + "%"
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("label_small")
        color: Theme.color("on_surface_variant")
    }
}
