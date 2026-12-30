import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

FocusScope {
    id: root
    property alias text: input.text
    property string placeholderText: ""
    property string errorText: ""
    property bool invalid: false
    property bool enabled: true
    property string accessibleName: placeholderText
    signal textEdited(string newText)
    signal accepted()

    implicitWidth: Theme.fontSize("body_medium") * 16
    implicitHeight: Theme.lineHeight("body_medium") + Theme.space["xl"]
        + (errorText.length > 0 ? Theme.lineHeight("body_small") + Theme.space["xs"] : 0)
    opacity: enabled ? 1.0 : 0.38
    activeFocusOnTab: enabled
    Material.roundedScale: Material.ExtraSmallScale
    Material.elevation: 0
    Accessible.role: Accessible.EditableText
    Accessible.name: accessibleName

    Rectangle {
        id: background
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        height: Theme.lineHeight("body_medium") + Theme.space["xl"]
        radius: Theme.radius("extra_small")
        color: Theme.color("surface_container_lowest")
        border.width: root.activeFocus || root.invalid ? 2 : 1
        border.color: root.invalid
            ? Theme.color("error")
            : (root.activeFocus ? Theme.color("primary") : Theme.color("outline"))
    }

    Text {
        visible: input.text.length === 0
        anchors.left: background.left
        anchors.leftMargin: Theme.space["md"]
        anchors.verticalCenter: background.verticalCenter
        text: root.placeholderText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("body_medium")
        color: Theme.color("on_surface_variant")
    }

    TextInput {
        id: input
        anchors.left: background.left
        anchors.right: background.right
        anchors.leftMargin: Theme.space["md"]
        anchors.rightMargin: Theme.space["md"]
        anchors.verticalCenter: background.verticalCenter
        clip: true
        enabled: root.enabled
        color: Theme.color("on_surface")
        selectionColor: Theme.color("primary")
        selectedTextColor: Theme.color("on_primary")
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("body_medium")
        activeFocusOnTab: true
        onActiveFocusChanged: if (activeFocus) root.forceActiveFocus()
        onTextEdited: root.textEdited(input.text)
        onAccepted: root.accepted()

        MouseArea {
            anchors.fill: parent
            enabled: root.enabled
            cursorShape: Qt.IBeamCursor
            onPressed: {
                mouse.accepted = false
                input.forceActiveFocus()
            }
        }
    }

    Text {
        visible: root.errorText.length > 0
        anchors.left: parent.left
        anchors.leftMargin: Theme.space["sm"]
        anchors.top: background.bottom
        anchors.topMargin: Theme.space["xs"]
        text: root.errorText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("body_small")
        color: Theme.color("error")
    }
}
