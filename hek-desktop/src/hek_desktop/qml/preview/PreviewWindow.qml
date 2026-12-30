import QtQuick
import QtQuick.Controls
import Hek.Theme 1.0
import Hek.Bridge 1.0
import "../pages/preview"

ApplicationWindow {
    id: window
    visible: true
    width: 1120
    height: 880
    minimumWidth: 880
    minimumHeight: 640
    title: Tr.t("qml_preview.title")
    color: Theme.color("background")

    PreviewPage {
        anchors.fill: parent
        previewMode: PreviewData.mode
        sampleItems: PreviewData.sampleItems
    }
}
