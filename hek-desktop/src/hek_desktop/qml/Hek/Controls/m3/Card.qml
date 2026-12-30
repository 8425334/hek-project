import QtQuick
import QtQuick.Controls.Material
import QtQuick.Layouts
import Hek.Theme 1.0

Rectangle {
    id: root
    default property alias content: body.data
    property int padding: Theme.space["lg"]
    property int elevation: 1
    property Item body: ColumnLayout {
        id: body
        x: root.padding
        y: root.padding
        width: Math.max(0, root.width - root.padding * 2)
        spacing: Theme.space["sm"]
    }

    implicitWidth: body.implicitWidth + padding * 2
    implicitHeight: body.implicitHeight + padding * 2
    color: Theme.color("surface_container_low")
    radius: Theme.radius("medium")
    border.width: 1
    border.color: Theme.color("outline_variant")
    Material.roundedScale: Material.MediumScale
    Material.elevation: root.elevation
}
