import QtQuick

// A list of the labels page whose rows are refreshed from ``labels`` on every change WITHOUT losing the scroll position. The model is not bound to
// ``labels`` directly: a bound model is reset before any handler of ``changed`` runs, and a reset puts the list back at the top.
// ``source``: a function returning the array of rows. ``follow``: an index that is brought into view only when it is out of view.
ListView {
    id: view
    required property var source
    property int follow: -1
    property var rows: []
    model: rows
    clip: true

    Component.onCompleted: rows = source()

    Connections {
        target: labels
        function onChanged() { view.refreshRows() }
    }

    function refreshRows() {
        const y = view.contentY
        view.rows = view.source()
        view.contentY = Math.max(0, Math.min(y, view.contentHeight - view.height))
        Qt.callLater(function () {  // the content height is only final after the layout
            view.contentY = Math.max(0, Math.min(y, view.contentHeight - view.height))
            if (view.follow >= 0 && view.follow < view.count)
                view.positionViewAtIndex(view.follow, ListView.Visible)
        })
    }
}
