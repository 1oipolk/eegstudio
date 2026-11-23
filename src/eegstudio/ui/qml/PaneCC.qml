import QtQuick
import QtQuick.Controls

// The small pickers of a pane's title bar (montage, display filter): tall enough for the text, the list items as tall as the box.
// The default list item of a ComboBox shows the model's text; a delegate of our own has to say it again, or the list is blank.
ComboBox {
    id: pcc
    font.pixelSize: 10
    implicitHeight: 22
    topPadding: 0; bottomPadding: 0; leftPadding: 6; rightPadding: 22
    delegate: ItemDelegate {
        width: ListView.view ? ListView.view.width : pcc.width
        height: 22
        topPadding: 0; bottomPadding: 0; leftPadding: 6
        font.pixelSize: 10
        text: pcc.textRole ? (Array.isArray(pcc.model) ? modelData[pcc.textRole] : model[pcc.textRole]) : modelData
        highlighted: pcc.highlightedIndex === index
    }
    contentItem: Text {
        leftPadding: 0
        text: pcc.displayText
        font: pcc.font
        color: "#243746"
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    popup.font.pixelSize: 10
}
