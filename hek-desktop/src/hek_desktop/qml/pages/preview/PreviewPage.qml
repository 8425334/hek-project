import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QC
import Hek.Theme 1.0
import Hek.Controls 1.0

Rectangle {
    id: page
    property string previewMode: ""
    property var sampleItems: []
    property bool chipSelected: true
    property int acceptedCount: 0
    property string editedText: ""
    property bool showTooltip: true
    property string designMessage: ""

    color: Theme.color("background")

    QC.ScrollView {
        id: scroll
        anchors.fill: parent
        anchors.margins: Theme.space["xl"]
        contentWidth: availableWidth
        clip: true

        ColumnLayout {
            id: content
            width: scroll.availableWidth
            spacing: Theme.space["lg"]

            Text {
                Layout.fillWidth: true
                text: Tr.t("qml_preview.title")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSize("headline_medium")
                font.weight: Theme.fontWeight("headline_medium")
                color: Theme.color("on_background")
            }

            Text {
                Layout.fillWidth: true
                text: Tr.t("qml_preview.subtitle")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.fontSize("body_medium")
                color: Theme.color("on_surface_variant")
                wrapMode: Text.Wrap
            }

            Card {
                Layout.fillWidth: true
                elevation: 1

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.section_theme")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("title_medium")
                    font.weight: Theme.fontWeight("title_medium")
                    color: Theme.color("on_surface")
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Text {
                        text: Tr.t("qml_preview.mode")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_medium")
                        color: Theme.color("on_surface_variant")
                    }
                    Button {
                        text: Tr.t("qml_preview.mode_light")
                        outlined: Theme.mode === "light"
                        onClicked: Theme.applyMode("light")
                    }
                    Button {
                        text: Tr.t("qml_preview.mode_dark")
                        outlined: Theme.mode === "dark"
                        onClicked: Theme.applyMode("dark")
                    }
                    Text {
                        Layout.fillWidth: true
                        text: Tr.t("qml_preview.current_value", { "value": Theme.mode })
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_small")
                        color: Theme.color("on_surface_variant")
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Text {
                        text: Tr.t("qml_preview.language")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_medium")
                        color: Theme.color("on_surface_variant")
                    }
                    Button {
                        text: Tr.t("qml_preview.lang_en")
                        outlined: true
                        onClicked: Theme.setLanguage("en")
                    }
                    Button {
                        text: Tr.t("qml_preview.lang_zh")
                        outlined: true
                        onClicked: Theme.setLanguage("zh-CN")
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Text {
                        text: Tr.t("qml_preview.design_theme")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_medium")
                        color: Theme.color("on_surface_variant")
                    }
                    Row {
                        spacing: Theme.space["sm"]
                        Repeater {
                            model: Theme.availableDesignThemes
                            Text {
                                text: Tr.t(modelData.labelKey) + " (" + modelData.id + ")"
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSize("label_large")
                                color: Theme.color("on_surface")
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: Tr.t("qml_preview.current_value", { "value": Theme.designTheme })
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_small")
                        color: Theme.color("on_surface_variant")
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Button {
                        text: Tr.t("qml_preview.design_theme_reject")
                        outlined: true
                        onClicked: {
                            var ok = Theme.setDesignTheme("unknown-theme")
                            page.designMessage = ok
                                ? Tr.t("qml_preview.design_theme_accepted", { "id": "unknown-theme" })
                                : Tr.t("qml_preview.design_theme_rejected", { "id": "unknown-theme" })
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: page.designMessage
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_small")
                        color: Theme.color("error")
                        wrapMode: Text.Wrap
                    }
                }
            }

            Card {
                Layout.fillWidth: true
                elevation: 2

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.section_controls")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("title_medium")
                    font.weight: Theme.fontWeight("title_medium")
                    color: Theme.color("on_surface")
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.buttons")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("label_large")
                    color: Theme.color("on_surface_variant")
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Button {
                        text: Tr.t("qml_preview.button_primary")
                        onClicked: {
                            page.acceptedCount += 1
                        }
                    }
                    Button {
                        text: Tr.t("qml_preview.button_outlined")
                        outlined: true
                        onClicked: {
                            page.acceptedCount += 1
                        }
                    }
                    Button {
                        text: Tr.t("qml_preview.button_disabled")
                        enabled: false
                    }
                    Item {
                        implicitWidth: iconButton.implicitWidth
                        implicitHeight: iconButton.implicitHeight

                        IconButton {
                            id: iconButton
                            iconText: Tr.t("qml_preview.icon_add")
                            tooltip: Tr.t("qml_preview.icon_button_tooltip")
                            onClicked: page.showTooltip = !page.showTooltip
                        }
                        ToolTip {
                            target: iconButton
                            text: Tr.t("qml_preview.tooltip_text")
                            visible: page.showTooltip
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.textfield_label")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("label_large")
                    color: Theme.color("on_surface_variant")
                }

                TextField {
                    id: field
                    Layout.fillWidth: true
                    placeholderText: Tr.t("qml_preview.textfield_placeholder")
                    invalid: text.length === 0 && page.acceptedCount > 0
                    errorText: invalid ? Tr.t("qml_preview.textfield_error") : ""
                    onTextEdited: function(newText) {
                        page.editedText = newText
                    }
                    onAccepted: {
                        page.acceptedCount += 1
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.textfield_edited", { "value": page.editedText })
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_small")
                    color: Theme.color("on_surface_variant")
                }
                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.textfield_accepted", { "count": page.acceptedCount })
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_small")
                    color: Theme.color("on_surface_variant")
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.chips")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("label_large")
                    color: Theme.color("on_surface_variant")
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["sm"]

                    Chip {
                        label: Tr.t("qml_preview.chip_one")
                        selected: true
                    }
                    Chip {
                        label: Tr.t("qml_preview.chip_two")
                        selected: page.chipSelected
                        onClicked: page.chipSelected = !page.chipSelected
                    }
                    Chip {
                        label: Tr.t("qml_preview.chip_disabled")
                        enabled: false
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.progress")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("label_large")
                    color: Theme.color("on_surface_variant")
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["md"]

                    Text {
                        text: Tr.t("qml_preview.progress_determinate")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_small")
                        color: Theme.color("on_surface_variant")
                    }
                    Progress {
                        Layout.fillWidth: true
                        value: 0.65
                        showLabel: true
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space["md"]

                    Text {
                        text: Tr.t("qml_preview.progress_indeterminate")
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSize("body_small")
                        color: Theme.color("on_surface_variant")
                    }
                    Progress {
                        Layout.fillWidth: true
                        indeterminate: true
                        showLabel: true
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.tooltip_trigger")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_small")
                    color: Theme.color("on_surface_variant")
                }
            }

            Card {
                Layout.fillWidth: true
                elevation: 0

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.section_states")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("title_medium")
                    font.weight: Theme.fontWeight("title_medium")
                    color: Theme.color("on_surface")
                }
                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.state_empty")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_medium")
                    color: Theme.color("on_surface_variant")
                }
                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.state_error")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_medium")
                    color: Theme.color("error")
                }
                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.state_loading")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_medium")
                    color: Theme.color("on_surface_variant")
                }
            }

            Card {
                Layout.fillWidth: true
                elevation: 0

                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.section_data")
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("title_medium")
                    font.weight: Theme.fontWeight("title_medium")
                    color: Theme.color("on_surface")
                }
                Text {
                    Layout.fillWidth: true
                    text: Tr.t("qml_preview.current_value", { "value": page.previewMode })
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSize("body_small")
                    color: Theme.color("on_surface_variant")
                }
                Repeater {
                    model: page.sampleItems
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.space["sm"]
                        Text {
                            Layout.fillWidth: true
                            text: Tr.t(modelData.labelKey)
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSize("body_medium")
                            color: Theme.color("on_surface")
                            wrapMode: Text.Wrap
                        }
                        Text {
                            text: Tr.t("qml_preview.sample_value", { "value": modelData.value })
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSize("body_small")
                            color: Theme.color("on_surface_variant")
                        }
                    }
                }
            }

            Item {
                Layout.preferredHeight: Theme.space["xl"]
            }
        }
    }
}
