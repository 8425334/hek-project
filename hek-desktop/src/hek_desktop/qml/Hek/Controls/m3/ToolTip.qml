import QtQuick
import QtQuick.Controls.Material
import Hek.Theme 1.0

Rectangle {
    id: root
    property string text: ""
    // ``visible`` is inherited from Item (contract: property bool visible).
    property Item target: null

    visible: false
    z: 100
    width: tipText.implicitWidth + Theme.space["md"] * 2
    height: tipText.implicitHeight + Theme.space["sm"]
    radius: Theme.radius("extra_small")
    color: Theme.color("inverse_surface")
    border.width: 1
    border.color: Theme.color("outline")
    Material.roundedScale: Material.ExtraSmallScale
    Material.elevation: 2
    Accessible.name: root.text

    x: target ? target.x + (target.width - width) / 2 : 0
    y: target ? target.y - height - Theme.space["xs"] : 0

    Text {
        id: tipText
        anchors.centerIn: parent
        text: root.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSize("body_small")
        color: Theme.color("inverse_on_surface")
    }
}
