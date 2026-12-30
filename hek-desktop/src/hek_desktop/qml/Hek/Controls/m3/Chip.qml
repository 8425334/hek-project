import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

FocusScope {
    id: root
    property string label: ""
    property bool selected: false
    property bool enabled: true
    property string accessibleName: label
    signal clicked()

    implicitWidth: labelText.implicitWidth + Theme.space["lg"] * 2
    implicitHeight: Theme.lineHeight("label_medium") + Theme.space["sm"]
    opacity: enabled ? 1.0 : 0.38
    activeFocusOnTab: enabled
    Material.roundedScale: Material.SmallScale
    Material.elevation: 0
    Accessible.role: Accessible.Button
    Accessible.name: accessibleName
    Accessible.checkable: true
    Accessible.checked: selected

    Keys.onReturnPressed: if (enabled) root.clicked()
    Keys.onEnterPressed: if (enabled) root.clicked()
    Keys.onSpacePressed: if (enabled) root.clicked()

    Rectangle {
        anchors.fill: parent
        radius: Theme.radius("small")
        color: root.selected ? Theme.color("secondary_container") : Theme.color("surface_container_low")
        border.width: root.activeFocus || root.selected ? 2 : 1
        border.color: root.activeFocus
            ? Theme.color("primary")
            : (root.selected ? Theme.color("secondary") : Theme.color("outline"))
    }

    Text {
        id: labelText
        anchors.centerIn: parent
        text: root.label
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("label_medium")
        font.weight: Theme.fontWeight("label_medium")
        color: root.selected ? Theme.color("on_secondary_container") : Theme.color("on_surface_variant")
    }

    MouseArea {
        anchors.fill: parent
        enabled: root.enabled
        hoverEnabled: true
        cursorShape: root.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: {
            root.forceActiveFocus()
            root.clicked()
        }
    }
}
