import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

FocusScope {
    id: root
    property string text: ""
    property string iconText: ""
    property bool outlined: false
    property bool enabled: true
    property string accessibleName: text
    signal clicked()

    implicitWidth: contentRow.implicitWidth + Theme.space["xl"]
    implicitHeight: Theme.lineHeight("label_large") + Theme.space["md"]
    opacity: enabled ? 1.0 : 0.38
    activeFocusOnTab: enabled
    Material.roundedScale: Material.FullScale
    Material.elevation: outlined ? 0 : 1
    Accessible.role: Accessible.Button
    Accessible.name: accessibleName

    Keys.onReturnPressed: if (enabled) root.clicked()
    Keys.onEnterPressed: if (enabled) root.clicked()
    Keys.onSpacePressed: if (enabled) root.clicked()

    Rectangle {
        id: background
        anchors.fill: parent
        radius: Theme.radius("full")
        color: root.outlined
            ? (mouseArea.pressed ? Theme.color("surface_container_highest")
               : (mouseArea.containsMouse ? Theme.color("surface_container_high")
                  : Theme.color("surface_container_low")))
            : (mouseArea.pressed ? Theme.color("primary_pressed")
               : (mouseArea.containsMouse ? Theme.color("primary_hover")
                  : Theme.color("primary")))
        border.width: root.activeFocus ? 2 : (root.outlined ? 1 : 0)
        border.color: root.activeFocus
            ? Theme.color("secondary")
            : (root.outlined ? Theme.color("outline") : Theme.color("primary"))
    }

    Row {
        id: contentRow
        anchors.centerIn: parent
        spacing: Theme.space["sm"]

        Text {
            visible: root.iconText.length > 0
            anchors.verticalCenter: parent.verticalCenter
            text: root.iconText
            font.family: "Material Icons"
            font.pixelSize: Theme.fontSize("title_medium")
            color: root.outlined ? Theme.color("primary") : Theme.color("on_primary")
        }

        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: root.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.fontSize("label_large")
            font.weight: Theme.fontWeight("label_large")
            color: root.outlined ? Theme.color("primary") : Theme.color("on_primary")
        }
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
}
