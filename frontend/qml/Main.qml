import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import "."

// Grim Dynamic Island 💀 Idle: compact 420x64 pill — skull orb, waveform,
// "Grim", tiny mic, start/stop. Nothing else. Real backend events expand
// the pill (spring tokens); permission buttons exist ONLY inside a
// permission event; clicking the idle pill opens a minimal status panel.
// Dragging the pill moves the window (startSystemMove, clamped by
// main.py); Esc denies/cancels a permission/confirm ask (the window
// is shown/raised/activated on permissionRequested). Permission detail
// is exact and gets extra wrapped lines. No chips, no panels, no text
// input. All values are Theme tokens.
Window {
    id: win
    visible: true
    color: Theme.transparent
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
    title: "Grim"
    width: targetW + Theme.islandMargin * 2
    height: targetH + Theme.islandMargin * 2
    Behavior on width {
        NumberAnimation { duration: Theme.motionIsland
                          easing.bezierCurve: Theme.curveSpring }
    }
    Behavior on height {
        NumberAnimation { duration: Theme.motionIsland
                          easing.bezierCurve: Theme.curveSpring }
    }

    // MultiEffect glow needs GL; offscreen previews disable it (main.py).
    property bool effectsEnabled: true
    readonly property var isl: grim.island
    readonly property bool expanded: grim.islandExpanded
    readonly property bool status: grim.statusOpen && !expanded
        && !grim.envOpen
    property bool dropHover: false
    readonly property string kind: expanded ? (isl.kind || "event") : ""
    // Data card: fetched data (network/IP/research) shown as
    // key:value rows in the expanded pill — bridge-validated rows,
    // per-feature accent/phase, no chips/buttons, 8s auto-shrink.
    readonly property var dataRows: grim.currentRows || []
    readonly property bool isDataCard: expanded
        && kind === "data_card" && dataRows.length > 0
    readonly property int dataRowH: Theme.fontSm + Theme.spaceMd
    readonly property int dataCardH: Theme.islandEventShortH
        + Theme.spaceSm
        + Math.min(dataRows.length, 8) * dataRowH
        + (grim.dropActions.length > 0
           ? Theme.islandBtnH + Theme.spaceSm : 0)
    readonly property int targetW: grim.envOpen
        ? Theme.islandPermissionW
        : status ? Theme.islandStatusW
        : !expanded ? Theme.islandIdleW
        : isDataCard ? Theme.islandPermissionW
        : kind !== "event" ? Theme.islandPermissionW
        : isl.state === "error" ? Theme.islandErrorW
        : isl.category === "system" ? Theme.islandSystemW
        : Theme.islandEventW
    readonly property bool hasBar: expanded && kind === "event"
        && ((isl.progress !== undefined && isl.progress >= 0)
            || (isl.value !== undefined && isl.value >= 0))
    readonly property int targetH: grim.envOpen ? 640
        : status
        ? (grim.trayAvailable ? Theme.islandStatusH
                              : Theme.islandStatusTrayH)
        : !expanded ? Theme.islandIdleH
        : isDataCard ? dataCardH
        : kind !== "event" ? Theme.islandPermissionH
        : isl.state === "error" ? Theme.islandErrorH
        : isl.category === "system" ? Theme.islandSystemH
        : hasBar ? Theme.islandEventH
        : Theme.islandEventShortH
    readonly property bool waveActive: grim.syncState === "listening"
        || grim.syncState === "speaking" || grim.syncState === "thinking"
        || grim.syncState === "working"

    Binding { target: Theme; property: "reducedMotion"
              value: grim.reducedMotion }

    // Esc denies a permission ask / cancels a confirm / dismisses an
    // event. The ask activates the window (main.py), so this fires.
    Shortcut {
        sequence: "Escape"
        onActivated: grim.dismissIsland()
    }

    property int lastSeq: 0
    Connections {
        target: grim
        function onChanged() {
            if (grim.islandSeq !== win.lastSeq) {
                win.lastSeq = grim.islandSeq
                if (win.expanded && win.isl.state === "error"
                        && !Theme.reducedMotion)
                    shake.restart()
                if (win.expanded && !Theme.reducedMotion)
                    iconPop.restart()
            }
        }
    }

    function stateLabel() {
        switch (grim.syncState) {
        case "listening": return "Listening"
        case "speaking":  return "Speaking"
        case "thinking":  return "Thinking"
        case "working":   return "Working"
        case "permission": return "Permission needed"
        case "done":      return "Done"
        case "stopping":  return "Stopping"
        case "muted":     return "Muted"
        case "error":     return "Error"
        case "idle":      return "Ready"
        default:          return "Off"
        }
    }
    function stateColor() {
        switch (grim.syncState) {
        case "listening": return Theme.stateListening
        case "speaking":  return Theme.stateSpeaking
        case "thinking":  return Theme.stateThinking
        case "working":
        case "stopping":  return Theme.stateWorking
        case "done":      return Theme.stateDone
        case "permission": return Theme.statePermission
        case "error":     return Theme.stateError
        case "muted":     return Theme.danger
        default:          return Theme.stateIdle
        }
    }
    function badgeColor() {
        if (!expanded) return Theme.badgeNeutral
        if (isl.state === "error") return Theme.badgeDanger
        switch (isl.category) {
        case "web": return Theme.badgeWeb
        case "file": case "convert": case "vault": return Theme.badgeFile
        case "app": case "reminder": return Theme.badgeApp
        case "system": return Theme.badgeSystem
        default: return Theme.badgeNeutral
        }
    }
    // Unique animation phase per feature (core.island_events):
    // 474 features, 474 distinct signatures — hue variant, timing,
    // easing, motion pattern, badge dots/glyph, waveform skyline.
    readonly property var ph: expanded && isl.phase ? isl.phase : ({})
    readonly property string phPattern: ph.pattern || "pulse-ring"
    readonly property int phDur: Theme.reducedMotion ? 0
        : (ph.duration_ms || Theme.motionGlowPulse)
    readonly property int phDelay: Theme.reducedMotion ? 0
        : (ph.delay_ms || 0)
    readonly property real phAmp: ph.amplitude !== undefined
        ? ph.amplitude : 0.12
    readonly property int phDir: ph.direction === -1 ? -1 : 1
    function phEasing() {
        switch (ph.easing) {
        case "out-quart": return Easing.OutQuart
        case "in-out-sine": return Easing.InOutSine
        case "out-back": return Easing.OutBack
        case "in-out-cubic": return Easing.InOutCubic
        case "out-expo": return Easing.OutExpo
        case "in-out-quart": return Easing.InOutQuart
        case "out-quint": return Easing.OutQuint
        default: return Easing.OutCubic
        }
    }
    function accentColor() {
        // Per-feature phase accent variant (bridge-validated
        // #rrggbb); taxonomy accent, then category badge fallback.
        if (expanded && ph.accent_variant)
            return ph.accent_variant
        if (expanded && isl.accent)
            return isl.accent
        return badgeColor()
    }
    function accentSoft() {
        var c = accentColor()
        return Qt.rgba(c.r, c.g, c.b, 0.22)
    }
    readonly property string anim: expanded ? (isl.animation || "") : ""
    function waveColor(i) {
        var t = Theme.islandWaveBars > 1 ? i / (Theme.islandWaveBars - 1) : 0
        var a = t < 0.5 ? Theme.waveCyan : Theme.waveMid
        var b = t < 0.5 ? Theme.waveMid : Theme.waveViolet
        var u = t < 0.5 ? t * 2 : (t - 0.5) * 2
        return Qt.rgba(a.r + (b.r - a.r) * u, a.g + (b.g - a.g) * u,
                       a.b + (b.b - a.b) * u, 1)
    }
    // Icon allowlist mirrors bridge.ALLOWED_ICONS: an untrusted event
    // icon name can never become a path or a blank badge.
    readonly property var allowedIcons: [
        "accessibility", "activity", "app", "archive", "backup", "battery",
        "bluetooth", "book", "bookmark", "bot", "box", "brain",
        "brightness", "calendar", "camera", "check", "clock", "close",
        "cloud", "code", "contact", "convert", "cookie", "cpu",
        "database", "disk", "docker", "download", "edit", "email",
        "error", "file", "fingerprint", "flask", "folder", "form",
        "gear", "git", "globe", "grid", "hard-drive", "heart",
        "history", "home", "image", "key", "keyboard", "layers",
        "link", "list", "lock", "map", "media", "message",
        "mic", "mic-off", "monitor", "moon", "mouse", "music",
        "network", "note", "package", "palette", "phone", "play",
        "plug", "power", "presentation", "printer", "puzzle", "recovery",
        "refresh", "reminder", "remote", "research", "routine", "scanner",
        "search", "send", "server", "settings", "shield", "shield-check",
        "speaker", "spinner", "star", "stop", "system", "tab",
        "table", "temperature", "terminal", "trash", "undo", "unlock",
        "upload", "usb", "user", "users", "vault", "video",
        "volume", "waveform", "wifi", "wifi-off", "window", "youtube",
        "zap"]
    function iconSource(name) {
        return "../assets/icons/"
            + (allowedIcons.indexOf(name) >= 0 ? name : "system") + ".svg"
    }
    function waveAmp() {
        // Real mic level when pactl answered; honest state-driven
        // amplitude otherwise (never pretend a level we don't have).
        if (grim.micLevelLive && grim.syncState === "listening")
            return 0.15 + 0.85 * grim.micLevel
        switch (grim.syncState) {
        case "speaking": return 1.0
        case "listening": return 0.55
        case "working": return 0.45
        case "thinking": return 0.32
        case "muted": return 0.05
        default: return 0.12
        }
    }

    component TinyButton: Button {
        id: tb
        property string iconSource: ""
        property bool primary: false
        property bool danger: false
        implicitWidth: Theme.islandTinyBtn
        implicitHeight: Theme.islandTinyBtn
        scale: down ? Theme.scalePress : (hovered ? Theme.scaleHover : 1.0)
        Behavior on scale {
            NumberAnimation { duration: Theme.motionQuick
                              easing.bezierCurve: Theme.curveEaseOutFluid }
        }
        contentItem: Image {
            source: tb.iconSource
            width: Theme.iconMd; height: Theme.iconMd
            anchors.centerIn: parent
            sourceSize.width: Theme.iconMd * 2
            sourceSize.height: Theme.iconMd * 2
        }
        background: Rectangle {
            radius: Theme.islandTinyBtn / 2
            color: tb.danger ? "#c62828" : tb.primary ? (tb.hovered ? Theme.accentDeepHover
                                            : Theme.accentDeep)
                 : tb.hovered ? Theme.chipHover : Theme.chipBg
            border.width: Theme.borderWidth
            border.color: tb.primary ? Theme.transparent
                        : tb.hovered ? Theme.borderViolet : Theme.borderSubtle
            Behavior on color { ColorAnimation { duration: Theme.motionQuick } }
        }
    }

    component IslandButton: Button {
        id: ib
        property bool primary: false
        property bool danger: false
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontMd
        font.weight: Theme.fontWeightSemiBold
        implicitHeight: Theme.islandBtnH
        scale: down ? Theme.scalePress : 1.0
        Behavior on scale {
            NumberAnimation { duration: Theme.motionQuick
                              easing.bezierCurve: Theme.curveEaseOutFluid }
        }
        contentItem: Text {
            text: ib.text
            color: (ib.primary || ib.danger) ? Theme.textOnAccent
                                             : Theme.textSecondary
            font: ib.font
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: Theme.radiusMd
            color: ib.danger ? (ib.hovered ? Theme.danger : Theme.dangerBg)
                 : ib.primary ? (ib.hovered ? Theme.accentDeepHover
                                            : Theme.accentDeep)
                 : ib.hovered ? Theme.chipHover : Theme.chipBg
            border.width: Theme.borderWidth
            border.color: (ib.primary || ib.danger) ? Theme.transparent
                        : ib.hovered ? Theme.borderViolet : Theme.borderSubtle
            Behavior on color { ColorAnimation { duration: Theme.motionQuick } }
            layer.enabled: win.effectsEnabled && ib.primary
            layer.effect: MultiEffect {
                shadowEnabled: true; shadowColor: Theme.shadow
                shadowBlur: Theme.shadowBlur
                shadowOpacity: Theme.shadowOpacity
            }
        }
    }

    component Orb: Item {
        id: orb
        implicitWidth: Theme.islandOrb
        implicitHeight: Theme.islandOrb
        property real pulse: 0
        SequentialAnimation on pulse {
            loops: Animation.Infinite
            running: win.waveActive && !Theme.reducedMotion
            NumberAnimation { from: 0; to: 1
                duration: Theme.motionGlowPulse
                easing.type: Theme.easePulse }
            NumberAnimation { from: 1; to: 0
                duration: Theme.motionGlowPulse
                easing.type: Theme.easePulse }
        }
        Rectangle {
            anchors.centerIn: parent
            width: parent.width + Theme.spaceSm * orb.pulse
            height: width
            radius: width / 2
            color: Theme.transparent
            border.width: Theme.borderWidthStrong
            border.color: win.stateColor()
            opacity: win.waveActive
                ? Theme.glowPulseMax - (Theme.glowPulseMax
                    - Theme.glowPulseMin) * orb.pulse : 0
            Behavior on border.color {
                ColorAnimation { duration: Theme.motionFast }
            }
        }
        Rectangle {
            anchors.fill: parent
            radius: Theme.islandOrb / 2
            gradient: Gradient {
                GradientStop { position: 0; color: Theme.surfaceElevated }
                GradientStop { position: 1; color: Theme.bgCard }
            }
            border.width: Theme.borderWidthStrong
            border.color: win.stateColor()
            Behavior on border.color {
                ColorAnimation { duration: Theme.motionFast }
            }
            layer.enabled: win.effectsEnabled
            layer.effect: MultiEffect {
                shadowEnabled: true; shadowColor: win.stateColor()
                shadowBlur: Theme.orbGlowBlur
                shadowOpacity: win.waveActive ? Theme.shadowOpacityStrong
                                               : Theme.shadowOpacity
            }
        }
        Image {
            source: "../assets/skull.svg"
            width: Theme.islandSkull; height: Theme.islandSkull
            anchors.centerIn: parent
            sourceSize.width: Theme.islandSkull * 2
            sourceSize.height: Theme.islandSkull * 2
        }
    }

    Item {
        id: shakeWrap
        anchors.centerIn: parent
        width: win.targetW; height: win.targetH
        transform: Translate { id: shakeT }
        SequentialAnimation {
            id: shake
            NumberAnimation { target: shakeT; property: "x"
                to: -Theme.shakePx; duration: Theme.motionShake }
            NumberAnimation { target: shakeT; property: "x"
                to: Theme.shakePx; duration: Theme.motionShake }
            NumberAnimation { target: shakeT; property: "x"
                to: -Theme.shakePx * 0.6; duration: Theme.motionShake }
            NumberAnimation { target: shakeT; property: "x"
                to: Theme.shakePx * 0.6; duration: Theme.motionShake }
            NumberAnimation { target: shakeT; property: "x"
                to: 0; duration: Theme.motionShake }
        }

        Rectangle {
            id: pill
            anchors.fill: parent
            radius: win.expanded || win.status ? Theme.islandRadiusEvent
                                               : Theme.islandRadiusIdle
            Behavior on radius {
                NumberAnimation { duration: Theme.motionIsland
                                  easing.bezierCurve: Theme.curveSpringSoft }
            }
            gradient: Gradient {
                GradientStop { position: 0; color: Theme.islandBgTop }
                GradientStop { position: 1; color: Theme.islandBgBottom }
            }
            border.width: Theme.borderWidth
            border.color: win.expanded && win.isl.state === "error"
                          ? Theme.danger : Theme.islandBorder
            Behavior on border.color {
                ColorAnimation { duration: Theme.motionFast }
            }
            layer.enabled: win.effectsEnabled
            layer.effect: MultiEffect {
                shadowEnabled: true; shadowColor: Theme.shadow
                shadowBlur: Theme.shadowBlur
                shadowOpacity: Theme.shadowOpacity
                shadowVerticalOffset: Theme.shadowOffsetY
            }
            Rectangle {
                anchors.top: parent.top
                anchors.horizontalCenter: parent.horizontalCenter
                width: parent.width * 0.55; height: Theme.hairline
                color: Theme.highlightLine
            }
            MouseArea {
                anchors.fill: parent
                // Drag the frameless pill by its background; a plain
                // click (no drag past the threshold) toggles status.
                // Buttons sit above this area, so their clicks and
                // the permission buttons never start a drag.
                property point pressPos
                property bool dragging: false
                onPressed: function(mouse) {
                    pressPos = Qt.point(mouse.x, mouse.y)
                    dragging = false
                }
                onPositionChanged: function(mouse) {
                    if (!pressed || dragging)
                        return
                    var dx = mouse.x - pressPos.x
                    var dy = mouse.y - pressPos.y
                    if (Math.sqrt(dx * dx + dy * dy)
                            > Theme.dragThreshold) {
                        dragging = true
                        win.startSystemMove()
                    }
                }
                onClicked: {
                    if (!dragging)
                        grim.toggleStatus()
                    dragging = false
                }
                onPressAndHold: grim.openEnvSettings()
                onReleased: Qt.callLater(function() { dragging = false })
                Accessible.name: "Grim island — drag to move"
            }

            // idle: orb + Grim + waveform + mic + start/stop ONLY
            Item {
                id: idleRow
                anchors.fill: parent
                anchors.leftMargin: Theme.spaceMd
                anchors.rightMargin: Theme.spaceMd
                opacity: (!win.expanded && !win.status) ? 1 : 0
                visible: opacity > 0
                scale: opacity === 1 ? 1 : 0.97
                Behavior on opacity {
                    NumberAnimation { duration: Theme.motionCrossfade }
                }
                Behavior on scale {
                    NumberAnimation { duration: Theme.motionCrossfade
                        easing.bezierCurve: Theme.curveEaseOutFluid }
                }
                Orb {
                    id: idleOrb
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                }
                Row {
                    anchors.left: idleOrb.right
                    anchors.leftMargin: Theme.spaceMd
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spaceSm
                    Column {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 0
                        Text {
                            text: "Grim"
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontLg
                            font.weight: Theme.fontWeightSemiBold
                        }
                        Text {
                            text: win.stateLabel()
                                + (grim.latencyMs >= 0
                                   ? " · " + grim.latencyMs + "ms" : "")
                            color: win.stateColor()
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontXs
                            Behavior on color {
                                ColorAnimation { duration: Theme.motionFast }
                            }
                        }
                    }
                    Text {
                        visible: false
                        text: "Grim"
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontLg
                        font.weight: Theme.fontWeightSemiBold
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Rectangle {
                        visible: false
                        width: Theme.statusDot - 2
                        height: Theme.statusDot - 2
                        radius: width / 2
                        color: win.stateColor()
                        anchors.verticalCenter: parent.verticalCenter
                        Behavior on color {
                            ColorAnimation { duration: Theme.motionFast }
                        }
                    }
                }
                Row {
                    id: wave
                    anchors.centerIn: parent
                    anchors.horizontalCenterOffset: Theme.spaceLg
                    spacing: Theme.waveBarSpacing
                    property real phase: 0
                    Timer {
                        interval: Theme.motionWaveTick
                        repeat: true
                        running: win.waveActive && idleRow.visible
                                 && !Theme.reducedMotion
                        onTriggered: wave.phase += 0.42
                    }
                    Repeater {
                        model: Theme.islandWaveBars
                        Rectangle {
                            required property int index
                            width: Theme.waveBarWidth
                            radius: Theme.waveBarWidth / 2
                            color: win.waveColor(index)
                            opacity: win.waveActive ? 1 : Theme.waveIdleOpacity
                            anchors.verticalCenter: parent.verticalCenter
                            height: Theme.waveBarMin + (Theme.islandWaveH
                                - Theme.waveBarMin) * win.waveAmp()
                                * (0.35 + 0.65 * Math.abs(Math.sin(
                                    wave.phase * (win.ph.frequency || 1)
                                    + index * 0.55
                                    + (win.ph.offset || 0) / 160.0)))
                            Behavior on height {
                                NumberAnimation {
                                    duration: Theme.motionWaveTick
                                              + Theme.motionMicro
                                    easing.bezierCurve: Theme.curveEaseOutFluid }
                            }
                        }
                    }
                }
                Rectangle {
                    visible: grim.queueCount > 0
                    anchors.right: idleButtons.left
                    anchors.rightMargin: Theme.spaceSm
                    anchors.verticalCenter: parent.verticalCenter
                    height: Theme.queueBadgeH
                    width: queueText.width + Theme.spaceMd
                    radius: Theme.queueBadgeH / 2
                    color: Theme.chipHover
                    border.width: Theme.borderWidth
                    border.color: Theme.borderViolet
                    Text {
                        id: queueText
                        anchors.centerIn: parent
                        text: "+" + grim.queueCount + " queued"
                        color: Theme.violetPale
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontXs
                        font.weight: Theme.fontWeightSemiBold
                    }
                }
                Row {
                    id: idleButtons
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spaceSm
                    TinyButton {
                        visible: grim.permissionMode === "autonomous"
                        danger: true
                        iconSource: "../assets/icons/stop.svg"
                        onClicked: grim.killSwitch()
                        Accessible.name: "Kill switch, beast off"
                    }
                    TinyButton {
                        iconSource: grim.micMuted
                            ? "../assets/icons/mic-off.svg"
                            : "../assets/icons/mic.svg"
                        onClicked: grim.toggleMic()
                        Accessible.name: grim.micMuted ? "Unmute mic"
                                                       : "Mute mic"
                    }
                    TinyButton {
                        primary: !grim.backendRunning
                        enabled: !grim.backendStopping
                        opacity: grim.backendStopping
                                 ? Theme.disabledOpacity : 1
                        iconSource: (grim.backendRunning
                                     || grim.backendStopping)
                            ? "../assets/icons/stop.svg"
                            : "../assets/icons/play.svg"
                        onClicked: grim.toggleBackend()
                        Accessible.name: grim.backendStopping
                            ? "Grim stopping"
                            : grim.backendRunning
                            ? "Stop Grim" : "Start Grim"
                    }
                }
            }

            // event content
            Item {
                id: eventBox
                anchors.fill: parent
                anchors.margins: Theme.islandPadV
                anchors.leftMargin: Theme.islandPadH
                anchors.rightMargin: Theme.islandPadH
                opacity: win.expanded ? 1 : 0
                visible: opacity > 0
                scale: opacity === 1 ? 1 : 0.97
                transform: Translate {
                    y: (1 - eventBox.opacity) * Theme.riseSmallPx
                }
                Behavior on opacity {
                    NumberAnimation { duration: Theme.motionCrossfade }
                }
                Behavior on scale {
                    NumberAnimation { duration: Theme.motionRise
                        easing.bezierCurve: Theme.curveEaseOutFluid }
                }
                Row {
                    id: headerRow
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: Theme.spaceMd
                    Item {
                        width: Theme.countdownRing
                        height: Theme.countdownRing
                        Canvas {
                            id: countdownRing
                            anchors.fill: parent
                            visible: win.kind === "permission"
                                     || win.kind === "confirm"
                            property real frac: grim.permissionFraction
                            onFracChanged: requestPaint()
                            onVisibleChanged: requestPaint()
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.reset()
                                var cx = width / 2, cy = height / 2
                                var r = width / 2 - Theme.countdownStroke
                                ctx.lineWidth = Theme.countdownStroke
                                ctx.strokeStyle = Theme.chipBg
                                ctx.beginPath()
                                ctx.arc(cx, cy, r, 0, Math.PI * 2)
                                ctx.stroke()
                                ctx.strokeStyle = Theme.statePermission
                                ctx.lineCap = "round"
                                ctx.beginPath()
                                ctx.arc(cx, cy, r, -Math.PI / 2,
                                        -Math.PI / 2
                                        + Math.PI * 2 * frac)
                                ctx.stroke()
                            }
                        }
                    Rectangle {
                        id: eventBadge
                        anchors.centerIn: parent
                        width: Theme.islandIconBadge
                        height: Theme.islandIconBadge
                        radius: Theme.islandIconBadge / 2
                        color: win.accentSoft()
                        SequentialAnimation {
                            id: iconPop
                            PauseAnimation { duration: win.phDelay }
                            NumberAnimation {
                                target: eventBadge; property: "scale"
                                from: 0.8; to: 1 + win.phAmp
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 6)
                                easing.type: win.phEasing() }
                            NumberAnimation {
                                target: eventBadge; property: "scale"
                                from: 1 + win.phAmp; to: 1.0
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 6)
                                easing.type: win.phEasing() }
                        }
                        border.width: Theme.borderWidth
                        border.color: win.accentColor()
                        Behavior on color {
                            ColorAnimation { duration: Theme.motionFast }
                        }
                        SequentialAnimation on scale {
                            loops: Animation.Infinite
                            running: win.expanded
                                && win.isl.state === "running"
                                && (win.anim === "pulse"
                                    || win.anim === "ring"
                                    || win.anim === "wave"
                                    || win.phPattern === "pulse-ring"
                                    || win.phPattern === "bounce")
                                && !Theme.reducedMotion
                            NumberAnimation { from: 1; to: 1 + win.phAmp
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 2)
                                easing.type: win.phEasing() }
                            NumberAnimation { from: 1 + win.phAmp; to: 1
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 2)
                                easing.type: win.phEasing() }
                        }
                        // bounce pattern: badge hops on its own beat
                        SequentialAnimation on y {
                            loops: Animation.Infinite
                            running: win.expanded
                                && win.isl.state === "running"
                                && win.phPattern === "bounce"
                                && !Theme.reducedMotion
                            NumberAnimation { from: 0
                                to: -Theme.spaceSm * win.phAmp * 4
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 3)
                                easing.type: win.phEasing() }
                            NumberAnimation {
                                to: 0
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur / 3)
                                easing.type: Easing.OutBounce }
                        }
                        Image {
                            id: eventIcon
                            RotationAnimation on rotation {
                                from: 0; to: 360 * win.phDir
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur)
                                loops: Animation.Infinite
                                running: win.expanded
                                    && win.isl.state === "running"
                                    && (win.anim === "spin"
                                        || win.phPattern === "spin")
                                    && !Theme.reducedMotion
                            }
                            source: win.iconSource(win.isl.icon)
                            width: Theme.islandIcon; height: Theme.islandIcon
                            anchors.centerIn: parent
                            sourceSize.width: Theme.islandIcon * 2
                            sourceSize.height: Theme.islandIcon * 2
                            onStatusChanged: {
                                if (status === Image.Error
                                        && source.toString().indexOf(
                                               "system.svg") < 0)
                                    source = "../assets/icons/system.svg"
                            }
                        }
                    }

                    // Phase badge composition: dashed ring (dash count/
                    // gap + rotation speed/direction are per-feature),
                    // 3x3 dot pattern arc, department glyph chip.
                    Canvas {
                        id: phaseRing
                        anchors.centerIn: parent
                        width: Theme.countdownRing
                        height: Theme.countdownRing
                        visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                        property real rot: 0
                        onRotChanged: requestPaint()
                        Connections {
                            target: win
                            function onPhChanged() { phaseRing.requestPaint() }
                        }
                        NumberAnimation on rot {
                            from: 0; to: 360 * win.phDir
                            duration: Math.max(Theme.motionMicro,
                                win.phDur * 2)
                            loops: Animation.Infinite
                            running: phaseRing.visible
                                && win.isl.state === "running"
                                && !Theme.reducedMotion
                        }
                        onPaint: {
                            var ctx = getContext("2d")
                            ctx.reset()
                            var cx = width / 2, cy = height / 2
                            var r = width / 2 - Theme.countdownStroke
                            var dash = win.ph.ring_dash || [6, 4]
                            ctx.lineWidth = Theme.countdownStroke
                            ctx.strokeStyle = win.accentColor()
                            ctx.globalAlpha = 0.75
                            ctx.setLineDash([dash[0], dash[1]])
                            ctx.beginPath()
                            ctx.arc(cx, cy, r,
                                    rot * Math.PI / 180
                                        + (win.ph.offset || 0) / 160.0,
                                    rot * Math.PI / 180
                                        + (win.ph.offset || 0) / 160.0
                                        + Math.PI * 2)
                            ctx.stroke()
                            ctx.setLineDash([])
                            ctx.globalAlpha = 1
                            // ring-fill pattern: solid arc grows
                            if (win.phPattern === "ring-fill"
                                    && win.isl.state === "running") {
                                ctx.lineWidth = Theme.countdownStroke + 1
                                ctx.beginPath()
                                ctx.arc(cx, cy, r - 3, -Math.PI / 2,
                                        -Math.PI / 2 + Math.PI * 2
                                        * ((rot % 360) / 360))
                                ctx.stroke()
                            }
                        }
                    }
                    Repeater {
                        model: 9
                        Rectangle {
                            required property int index
                            visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                                && (win.ph.dot_pattern || "101010101")
                                    .charAt(index) === "1"
                            width: Theme.spaceXs; height: Theme.spaceXs
                            radius: Theme.spaceXs / 2
                            color: win.accentColor()
                            x: Theme.countdownRing / 2 - width / 2
                               + Math.cos(index / 9 * Math.PI * 2
                                   + (win.ph.offset || 0) / 160.0)
                                 * (Theme.countdownRing / 2
                                    - Theme.countdownStroke)
                            y: Theme.countdownRing / 2 - height / 2
                               + Math.sin(index / 9 * Math.PI * 2
                                   + (win.ph.offset || 0) / 160.0)
                                 * (Theme.countdownRing / 2
                                    - Theme.countdownStroke)
                        }
                    }
                    Rectangle {
                        // department glyph chip on the badge corner
                        visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        width: Theme.iconMd; height: Theme.iconMd
                        radius: Theme.iconMd / 2
                        color: Theme.surfaceElevated
                        border.width: Theme.borderWidth
                        border.color: win.accentColor()
                        Image {
                            source: win.iconSource(win.ph.dept_glyph)
                            width: Theme.iconSm; height: Theme.iconSm
                            anchors.centerIn: parent
                            sourceSize.width: Theme.iconSm * 2
                            sourceSize.height: Theme.iconSm * 2
                        }
                    }
                    Rectangle {
                        // orbit pattern: satellite dot circles the badge
                        id: orbitDot
                        visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                            && win.phPattern === "orbit"
                            && win.isl.state === "running"
                        width: Theme.spaceSm; height: Theme.spaceSm
                        radius: Theme.spaceSm / 2
                        color: win.accentColor()
                        property real ang: 0
                        NumberAnimation on ang {
                            from: 0; to: 360 * win.phDir
                            duration: Math.max(Theme.motionMicro,
                                win.phDur)
                            loops: Animation.Infinite
                            running: orbitDot.visible
                                && !Theme.reducedMotion
                        }
                        x: Theme.countdownRing / 2 - width / 2
                           + Math.cos(ang * Math.PI / 180)
                             * Theme.countdownRing / 2
                        y: Theme.countdownRing / 2 - height / 2
                           + Math.sin(ang * Math.PI / 180)
                             * Theme.countdownRing / 2
                    }
                    Rectangle {
                        // shimmer-sweep pattern across the badge
                        id: badgeSweep
                        visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                            && win.phPattern === "shimmer-sweep"
                            && win.isl.state === "running"
                            && !Theme.reducedMotion
                        anchors.verticalCenter: parent.verticalCenter
                        width: Theme.spaceMd
                        height: Theme.islandIconBadge
                        radius: Theme.radiusSm
                        color: Theme.highlightLine
                        opacity: 0.5
                        SequentialAnimation on x {
                            loops: Animation.Infinite
                            running: badgeSweep.visible
                            NumberAnimation {
                                from: win.phDir > 0 ? 0
                                    : Theme.countdownRing
                                to: win.phDir > 0 ? Theme.countdownRing
                                    : 0
                                duration: Math.max(Theme.motionMicro,
                                    win.phDur)
                                easing.type: win.phEasing() }
                        }
                    }
                    Row {
                        // wave-bars pattern: feature skyline mini-bars
                        visible: win.expanded && (win.kind === "event"
                                || win.kind === "data_card")
                            && win.phPattern === "wave-bars"
                            && win.isl.state === "running"
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        spacing: Theme.hairline
                        Repeater {
                            model: 9
                            Rectangle {
                                required property int index
                                width: Theme.spaceXs / 2
                                radius: width / 2
                                color: win.accentColor()
                                anchors.bottom: parent.bottom
                                height: Theme.spaceXs
                                    + Theme.spaceMd
                                    * (((win.ph.wave_bars || [])[index * 2]
                                        || 400) / 1000)
                            }
                        }
                    }
                    }
                    Column {
                        width: parent.width - Theme.countdownRing
                               - Theme.spaceMd * 2 - Theme.iconXl
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Theme.spaceXs
                        Text {
                            text: win.isl.title || ""
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontLg
                            font.weight: Theme.fontWeightSemiBold
                            elide: Text.ElideRight
                            width: parent.width
                        }
                        Text {
                            text: win.isl.detail || ""
                            visible: text !== ""
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSm
                            // Permission/confirm detail is the exact
                            // action being approved: wrap anywhere
                            // (long paths/commands) over extra lines.
                            wrapMode: (win.kind === "permission"
                                       || win.kind === "confirm")
                                      ? Text.WrapAnywhere : Text.Wrap
                            maximumLineCount: (win.kind === "permission"
                                               || win.kind === "confirm")
                                ? Theme.islandDetailLinesPermission
                                : Theme.islandDetailLines
                            elide: Text.ElideRight
                            width: parent.width
                        }
                        Text {
                            visible: text !== ""
                            text: [win.isl.dept || "", grim.toolName,
                                   grim.elapsedText,
                                   grim.queueCount > 0
                                       ? "+" + grim.queueCount + " queued"
                                       : "",
                                   (win.kind === "permission"
                                    || win.kind === "confirm")
                                       && grim.permissionRemaining >= 0
                                       ? grim.permissionRemaining + "s"
                                       : ""].filter(
                                       function(x) { return x !== "" }
                                   ).join(" · ")
                            color: Theme.textFaint
                            font.family: Theme.fontMono
                            font.pixelSize: Theme.fontXs
                            elide: Text.ElideRight
                            width: parent.width
                        }
                    }
                    Item {
                        width: Theme.iconXl; height: Theme.islandIconBadge
                        Text {
                            visible: win.isl.total > 0
                                     && win.isl.state === "running"
                            text: win.isl.done + "/" + win.isl.total
                            color: Theme.violetPale
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.fontSm
                            font.weight: Theme.fontWeightSemiBold
                            anchors.centerIn: parent
                        }
                        Image {
                            id: spinner
                            visible: win.isl.state === "running"
                                     && !(win.isl.total > 0)
                                     && win.kind === "event"
                                     && win.anim === ""
                            source: "../assets/icons/spinner.svg"
                            width: Theme.iconLg; height: Theme.iconLg
                            anchors.centerIn: parent
                            sourceSize.width: Theme.iconLg * 2
                            sourceSize.height: Theme.iconLg * 2
                            RotationAnimation on rotation {
                                from: 0; to: 360
                                duration: Theme.motionSpin
                                loops: Animation.Infinite
                                running: spinner.visible
                                         && !Theme.reducedMotion
                            }
                        }
                        Image {
                            visible: win.isl.state === "done"
                            scale: visible ? 1 : 0.6
                            // check-draw pattern: check sweeps in
                            rotation: visible ? 0
                                : (win.phPattern === "check-draw"
                                   ? -30 : -12) * win.phDir
                            Behavior on scale {
                                NumberAnimation {
                                    duration: Math.max(
                                        Theme.motionMicro,
                                        win.phDur / 4)
                                    easing.type: win.phEasing() }
                            }
                            Behavior on rotation {
                                NumberAnimation {
                                    duration: Math.max(
                                        Theme.motionMicro,
                                        win.phDur / 4)
                                    easing.type: win.phEasing() }
                            }
                            source: "../assets/icons/check.svg"
                            width: Theme.iconLg; height: Theme.iconLg
                            anchors.centerIn: parent
                            sourceSize.width: Theme.iconLg * 2
                            sourceSize.height: Theme.iconLg * 2
                        }
                        Image {
                            visible: win.isl.state === "error"
                            source: "../assets/icons/error.svg"
                            width: Theme.iconLg; height: Theme.iconLg
                            anchors.centerIn: parent
                            sourceSize.width: Theme.iconLg * 2
                            sourceSize.height: Theme.iconLg * 2
                        }
                        TinyButton {
                            visible: win.kind === "permission"
                                     || win.kind === "confirm"
                            iconSource: "../assets/icons/close.svg"
                            anchors.centerIn: parent
                            onClicked: grim.dismissIsland()
                            Accessible.name: "Deny"
                        }
                    }
                }
                // data-card rows: key:value, accent keys, height
                // adapts to row count (capped at 8 by the bridge);
                // stagger collapses under reduced motion (tokens).
                Column {
                    id: dataCol
                    visible: win.isDataCard
                    anchors.top: headerRow.bottom
                    anchors.topMargin: Theme.spaceSm
                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: 0
                    opacity: win.isDataCard ? 1 : 0
                    Behavior on opacity {
                        NumberAnimation {
                            duration: Theme.motionCrossfade }
                    }
                    Rectangle {
                        width: parent.width
                        height: Theme.hairline
                        color: win.accentSoft()
                    }
                    Repeater {
                        model: win.dataRows
                        Row {
                            required property var modelData
                            required property int index
                            width: dataCol.width
                            height: win.dataRowH
                            spacing: Theme.spaceMd
                            opacity: win.isDataCard ? 1 : 0
                            Behavior on opacity {
                                NumberAnimation {
                                    duration: Theme.motionCrossfade
                                        + index * Theme.motionStagger }
                            }
                            Text {
                                text: modelData.key || ""
                                width: Theme.islandSystemW * 0.30
                                anchors.verticalCenter: parent.verticalCenter
                                color: win.accentColor()
                                font.family: Theme.fontMono
                                font.pixelSize: Theme.fontSm
                                font.weight: Theme.fontWeightSemiBold
                                elide: Text.ElideRight
                            }
                            Text {
                                text: modelData.value || ""
                                width: dataCol.width
                                       - Theme.islandSystemW * 0.30
                                       - Theme.spaceMd
                                anchors.verticalCenter: parent.verticalCenter
                                color: Theme.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSm
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
                Row {
                    // drop-card actions: only inside the expanded card
                    visible: win.isDataCard
                        && grim.dropActions.length > 0
                    anchors.top: dataCol.bottom
                    anchors.topMargin: Theme.spaceSm
                    anchors.left: parent.left
                    anchors.right: parent.right
                    spacing: Theme.spaceSm
                    Repeater {
                        model: grim.dropActions
                        IslandButton {
                            required property string modelData
                            text: modelData === "open" ? "Open karo"
                                : modelData === "copy_path"
                                  ? "Path copy" : "Convert"
                            width: (parent.width
                                - Theme.spaceSm
                                  * (grim.dropActions.length - 1))
                                / Math.max(1, grim.dropActions.length)
                            onClicked: grim.dropAction(modelData)
                        }
                    }
                }
                Rectangle {
                    visible: win.kind === "event"
                             && ((win.isl.progress !== undefined
                                  && win.isl.progress >= 0)
                                 || (win.isl.value !== undefined
                                     && win.isl.value >= 0))
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: Theme.islandProgressH
                    radius: Theme.islandProgressH / 2
                    color: Theme.chipBg
                    Rectangle {
                        height: parent.height
                        radius: parent.radius
                        width: parent.width * Math.max(0, Math.min(100,
                            win.isl.progress >= 0 ? win.isl.progress
                                                  : win.isl.value)) / 100
                        Behavior on width {
                            NumberAnimation { duration: Theme.motionFast
                                easing.bezierCurve: Theme.curveEaseOutFluid }
                        }
                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0; color: Theme.waveCyan }
                            GradientStop { position: 1; color: win.accentColor() }
                        }
                        Rectangle {
                            id: shimmer
                            visible: win.isl.state === "running"
                                     && !Theme.reducedMotion
                            width: parent.width * 0.35
                            height: parent.height
                            radius: parent.radius
                            color: Theme.highlightLine
                            opacity: 0.55
                            SequentialAnimation on x {
                                loops: Animation.Infinite
                                running: shimmer.visible
                                NumberAnimation {
                                    from: win.phDir > 0 ? -shimmer.width
                                        : shimmer.parent.width
                                    to: win.phDir > 0
                                        ? shimmer.parent.width
                                        : -shimmer.width
                                    duration: Math.max(
                                        Theme.motionMicro, win.phDur)
                                    easing.type: win.phEasing() }
                            }
                        }
                    }
                }
                // permission buttons — ONLY inside a permission event
                Row {
                    visible: win.kind === "permission"
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    spacing: Theme.spaceSm
                    IslandButton {
                        text: "Once"
                        width: (parent.width - Theme.spaceSm * 2) / 3
                        onClicked: grim.answerPermission("once")
                    }
                    IslandButton {
                        text: "Session"
                        width: (parent.width - Theme.spaceSm * 2) / 3
                        onClicked: grim.answerPermission("session")
                    }
                    IslandButton {
                        text: "Full"
                        primary: true
                        width: (parent.width - Theme.spaceSm * 2) / 3
                        onClicked: grim.answerPermission("full")
                    }
                }
                Row {
                    visible: win.kind === "confirm"
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    spacing: Theme.spaceSm
                    IslandButton {
                        text: "Cancel"
                        width: (parent.width - Theme.spaceSm) / 2
                        onClicked: grim.answerConfirm(false)
                    }
                    IslandButton {
                        text: "Confirm"
                        danger: true
                        width: (parent.width - Theme.spaceSm) / 2
                        onClicked: grim.answerConfirm(true)
                    }
                }
            }


            // ENV dialog overlay: paste keys inside Grim, masked,
            // saved 0600 to ~/.config/grim/.env by the bridge.
            Item {
                id: envBox
                anchors.fill: parent
                anchors.margins: Theme.islandPadV
                anchors.leftMargin: Theme.islandPadH
                anchors.rightMargin: Theme.islandPadH
                visible: grim.envOpen
                opacity: grim.envOpen ? 1 : 0
                Behavior on opacity {
                    NumberAnimation { duration: Theme.motionCrossfade }
                }
                Column {
                    anchors.fill: parent
                    spacing: Theme.spaceSm
                    Text {
                        text: "🔑 API Keys — yahan paste karo"
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontLg
                        font.weight: Theme.fontWeightSemiBold
                    }
                    Text {
                        text: "Khaali field = purani value rahegi. "
                            + "Save: ~/.config/grim/.env (0600)"
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSm
                        wrapMode: Text.WordWrap
                        width: envBox.width
                    }
                    Repeater {
                        model: [
                            ["LIVEKIT_URL", "wss://...livekit.cloud", false],
                            ["LIVEKIT_API_KEY", "API...", true],
                            ["LIVEKIT_API_SECRET", "secret", true],
                            ["GOOGLE_API_KEY", "AIza...", true],
                            ["OPENWEATHER_API_KEY", "weather key (optional)", true],
                            ["GMAIL_ADDRESS", "you@gmail.com (optional)", false],
                            ["GMAIL_APP_PASSWORD", "app password (optional)", true]
                        ]
                        Column {
                            required property var modelData
                            required property int index
                            width: envBox.width
                            spacing: 2
                            Text {
                                text: modelData[0] + "  ·  abhi: "
                                    + (grim.envMasked[modelData[0]]
                                       || "not set")
                                color: Theme.textFaint
                                font.family: Theme.fontMono
                                font.pixelSize: Theme.fontXs
                            }
                            TextField {
                                id: envField
                                objectName: "envField" + index
                                width: envBox.width
                                placeholderText: modelData[1]
                                echoMode: modelData[2]
                                    ? TextInput.Password
                                    : TextInput.Normal
                                color: Theme.text
                                font.family: Theme.fontMono
                                font.pixelSize: Theme.fontSm
                                background: Rectangle {
                                    radius: Theme.radiusMd
                                    color: Theme.chipBg
                                    border.width: Theme.borderWidth
                                    border.color: Theme.borderSubtle
                                }
                            }
                        }
                    }
                    Text {
                        visible: grim.envError.length > 0
                        text: grim.envError
                        color: Theme.danger
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSm
                        wrapMode: Text.WordWrap
                        width: envBox.width
                    }
                    Row {
                        width: envBox.width
                        spacing: Theme.spaceSm
                        IslandButton {
                            text: "Cancel"
                            width: (parent.width - Theme.spaceSm * 2) / 3
                            onClicked: grim.closeEnvSettings()
                        }
                        IslandButton {
                            text: "Save"
                            width: (parent.width - Theme.spaceSm * 2) / 3
                            onClicked: grim.saveEnv(
                                envBox.fieldText(0), envBox.fieldText(1),
                                envBox.fieldText(2), envBox.fieldText(3),
                                envBox.fieldText(4), envBox.fieldText(5),
                                envBox.fieldText(6), false)
                        }
                        IslandButton {
                            text: "Save + Restart"
                            primary: true
                            width: (parent.width - Theme.spaceSm * 2) / 3
                            onClicked: grim.saveEnv(
                                envBox.fieldText(0), envBox.fieldText(1),
                                envBox.fieldText(2), envBox.fieldText(3),
                                envBox.fieldText(4), envBox.fieldText(5),
                                envBox.fieldText(6), true)
                        }
                    }
                }
                function fieldText(i) {
                    var f = null
                    function walk(item) {
                        if (!item || f) return
                        if (item.objectName === "envField" + i) {
                            f = item; return
                        }
                        var kids = item.children || []
                        for (var j = 0; j < kids.length; j++)
                            walk(kids[j])
                    }
                    walk(envBox)
                    return f ? f.text : ""
                }
            }

            // Drag-drop: any file/link/text onto the Island.
            DropArea {
                anchors.fill: parent
                onEntered: function(drag) {
                    win.dropHover = true
                    drag.accept(Qt.CopyAction)
                }
                onExited: win.dropHover = false
                onDropped: function(drop) {
                    win.dropHover = false
                    grim.handleDrop(drop.urls, drop.text)
                    drop.accept(Qt.CopyAction)
                }
                Rectangle {
                    anchors.fill: parent
                    visible: win.dropHover
                    radius: Theme.radiusLg
                    color: Theme.transparent
                    border.width: 2
                    border.color: Theme.accent
                    Text {
                        anchors.centerIn: parent
                        text: "📥 Drop kar do — Grim bata dega kya hai"
                        color: Theme.text
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontMd
                        font.weight: Theme.fontWeightSemiBold
                    }
                }
            }

            // status panel (click pill) — permission layers always
            // visible; tray-fallback actions only when no tray
            Item {
                id: statusBox
                anchors.fill: parent
                anchors.margins: Theme.islandPadV
                anchors.leftMargin: Theme.islandPadH
                anchors.rightMargin: Theme.islandPadH
                opacity: win.status ? 1 : 0
                visible: opacity > 0
                Behavior on opacity {
                    NumberAnimation { duration: Theme.motionCrossfade }
                }
                Column {
                    anchors.fill: parent
                    spacing: Theme.spaceSm
                    Row {
                        spacing: Theme.spaceMd
                        Orb {}
                        Column {
                            anchors.verticalCenter: parent.verticalCenter
                            Text {
                                text: "Grim"
                                color: Theme.text
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontLg
                                font.weight: Theme.fontWeightSemiBold
                            }
                            Text {
                                text: win.stateLabel()
                                color: win.stateColor()
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSm
                            }
                        }
                    }
                    Repeater {
                        model: [
                            ["State", win.stateLabel()
                                      + (grim.latencyMs >= 0
                                         ? " · " + grim.latencyMs + "ms"
                                         : "")],
                            ["Queue", grim.queueCount > 0
                                      ? grim.queueTitles.join(", ")
                                      : "Empty"],
                            ["Backend", grim.backendStopping ? "Stopping"
                                      : grim.backendRunning ? "Running"
                                      : grim.crashed ? "Crashed" : "Off"],
                            ["Permission", grim.permissionMode],
                            ["Mic", grim.micMuted ? "Muted" : "On"],
                            ["Last activity", grim.lastActivity]
                        ]
                        Row {
                            required property var modelData
                            width: statusBox.width
                            spacing: Theme.spaceMd
                            Text {
                                text: modelData[0]
                                color: Theme.textFaint
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSm
                                width: Theme.islandIconBadge + Theme.spaceXl
                            }
                            Text {
                                text: modelData[1]
                                color: Theme.textSecondary
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.fontSm
                                elide: Text.ElideRight
                                width: parent.width - Theme.islandIconBadge
                                       - Theme.spaceXl - Theme.spaceMd
                            }
                        }
                    }
                    Text {
                        text: "LOGS"
                        color: Theme.textFaint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontXs
                        font.weight: Theme.fontWeightSemiBold
                        font.letterSpacing: Theme.letterSpacingLabel
                    }
                    Repeater {
                        model: grim.logs
                        Text {
                            required property string modelData
                            text: modelData
                            color: Theme.muted
                            font.family: Theme.fontMono
                            font.pixelSize: Theme.fontXs
                            elide: Text.ElideRight
                            width: statusBox.width
                        }
                    }
                    Text {
                        visible: grim.logs.length === 0
                        text: "No backend log lines yet."
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSm
                    }
                    // Tray-unavailable fallback: note + the tray actions,
                    // status panel only (idle pill stays clean, no chips)
                    Text {
                        visible: !grim.trayAvailable
                        text: "Tray unavailable — GNOME needs an "
                              + "AppIndicator extension. Actions:"
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontSm
                        wrapMode: Text.WordWrap
                        width: statusBox.width
                    }
                    Row {
                        visible: !grim.trayAvailable
                        width: statusBox.width
                        spacing: Theme.spaceSm
                        IslandButton {
                            text: grim.backendStopping ? "Stopping…"
                                  : grim.backendRunning ? "Stop Grim"
                                  : "Start Grim"
                            enabled: !grim.backendStopping
                            width: (parent.width - Theme.spaceSm) / 2
                            onClicked: grim.toggleBackend()
                        }
                        IslandButton {
                            text: grim.micMuted ? "Mic on" : "Mute mic"
                            width: (parent.width - Theme.spaceSm) / 2
                            onClicked: grim.toggleMic()
                        }
                    }
                    Row {
                        width: statusBox.width
                        spacing: Theme.spaceSm
                        IslandButton {
                            text: "🔑 API Keys / ENV paste karo"
                            width: parent.width - Theme.islandBtnH * 2
                                   - Theme.spaceSm
                            onClicked: grim.openEnvSettings()
                        }
                        IslandButton {
                            text: "Logs"
                            width: Theme.islandBtnH * 2
                            onClicked: grim.openLogs()
                        }
                    }
                    // Permission layers: ALWAYS visible (tray or not) —
                    // Mirza must see all 4, current highlighted.
                    Text {
                        text: "PERMISSION — current: "
                              + grim.permissionMode
                        color: grim.permissionMode === "autonomous"
                               ? Theme.danger : Theme.textFaint
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.fontXs
                        font.weight: Theme.fontWeightSemiBold
                        font.letterSpacing: Theme.letterSpacingLabel
                    }
                    Row {
                        id: permissionRow
                        width: statusBox.width
                        spacing: Theme.spaceSm
                        IslandButton {
                            text: "Once"
                            primary: grim.permissionMode === "once"
                            width: (parent.width - Theme.spaceSm * 3)
                                   * 0.17
                            onClicked: grim.setPermission("once")
                        }
                        IslandButton {
                            text: "Session"
                            primary: grim.permissionMode === "session"
                            width: (parent.width - Theme.spaceSm * 3)
                                   * 0.22
                            onClicked: grim.setPermission("session")
                        }
                        IslandButton {
                            text: "Full"
                            primary: grim.permissionMode === "full"
                            width: (parent.width - Theme.spaceSm * 3)
                                   * 0.17
                            onClicked: grim.setPermission("full")
                        }
                        IslandButton {
                            text: "🦾 Autonomous"
                            danger: true
                            opacity: grim.permissionMode
                                     === "autonomous" ? 1 : 0.82
                            width: (parent.width - Theme.spaceSm * 3)
                                   * 0.44
                            onClicked: grim.setPermission("autonomous")
                            Accessible.name: "Autonomous mode, "
                                + "confirm dialog opens"
                        }
                    }
                }
            }
        }
    }
}
