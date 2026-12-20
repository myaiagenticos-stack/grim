// Grim premium design tokens — single source of truth for the QML frontend.
// Dynamic Island: compact 420x64 pill, expands only on real backend events.
// No chip/button rows, no panels — see docs/FRONTEND.md.
// Every color / size / radius / duration in Main.qml comes from here.
// Usage (same directory):  import "."  then  Theme.bgCard, Theme.spaceMd, ...
pragma Singleton
import QtQuick

QtObject {
    id: root

    // ---------------------------------------------------------------- colors
    // Dark violet glass (#16121f family) + cyan->violet waveform.
    readonly property color bg: "#0d0b14"
    readonly property color background: bg
    readonly property color bgDeep: "#08060f"
    readonly property color bgCardTop: "#201a30"
    readonly property color bgCard: "#16121f"
    readonly property color bgCardBottom: "#100d18"
    readonly property color surface: "#1c1729"
    readonly property color surfaceElevated: "#241e38"
    readonly property color surfaceHover: "#2c2447"
    readonly property color surfacePressed: "#17122a"
    readonly property color fieldBg: "#120e1d"
    // Translucent fills (#AARRGGBB) — glass over any wallpaper
    readonly property color glass: "#f216121f"
    readonly property color glassLight: "#f5201a30"
    readonly property color glassPanel: "#e61d1830"
    readonly property color chipBg: "#12ffffff"
    readonly property color chipHover: "#24a78bfa"
    readonly property color segBg: "#14000000"
    readonly property color segSelected: "#598b5cf6"
    readonly property color panelBg: "#0dffffff"
    readonly property color rowBg: "#0affffff"
    readonly property color border: "#33ffffff"
    readonly property color glassBorder: "#2effffff"
    readonly property color borderSubtle: "#1cffffff"
    readonly property color borderViolet: "#668b5cf6"
    readonly property color highlightLine: "#40ffffff"
    readonly property color transparent: "#00000000"

    readonly property color accent: "#8b5cf6"
    readonly property color accentViolet: accent
    readonly property color violet: accent
    readonly property color accentDeep: "#7c3aed"
    readonly property color accentDeepHover: "#8b46f7"
    readonly property color violetLight: "#a78bfa"
    readonly property color violetPale: "#c4b5fd"
    readonly property color violetFaint: "#ddd6fe"
    readonly property color accentCyan: "#38bdf8"
    readonly property color cyan: accentCyan
    readonly property color cyanLight: "#7dd3fc"
    readonly property color textOnAccent: "#ffffff"

    // Waveform gradient stops (cyan -> ice -> violet)
    readonly property color waveCyan: "#38bdf8"
    readonly property color waveMid: "#e0f2fe"
    readonly property color waveViolet: "#a78bfa"

    readonly property color text: "#f7f5ff"
    readonly property color textPrimary: text
    readonly property color textSecondary: "#ddd6fe"
    readonly property color muted: "#a79fc4"
    readonly property color textMuted: muted
    readonly property color textFaint: "#8f87b8"
    readonly property color textDisabled: "#4b4560"

    readonly property color success: "#34d399"
    readonly property color successPale: "#a7f3d0"
    readonly property color warning: "#fbbf24"
    readonly property color danger: "#f87171"
    readonly property color dangerBg: "#33ef4444"
    // NOTE: no `error` alias — it collides with a built-in Qt signal name.
    readonly property color info: accentCyan

    // State accents (orb ring / status dot / glow) — one color per
    // backend state so the island reads at a glance:
    // violet listening, blue thinking/working, cyan speaking,
    // green done, amber permission, red error.
    readonly property color stateIdle: "#6b6488"
    readonly property color stateListening: violetLight
    readonly property color stateThinking: accentCyan
    readonly property color stateSpeaking: cyanLight
    readonly property color stateWorking: accentCyan
    readonly property color stateDone: success
    readonly property color statePermission: warning
    readonly property color stateError: danger

    // Glow / shadow
    readonly property color shadow: "#8b5cf6"
    readonly property real shadowOpacity: 0.32
    readonly property real shadowOpacityStrong: 0.55
    readonly property real shadowBlur: 0.72
    readonly property real orbGlowBlur: 0.85
    readonly property int shadowOffsetY: 8
    readonly property real glassOpacity: 0.95
    readonly property real disabledOpacity: 0.35
    readonly property real mutedOpacity: 0.60
    readonly property real waveIdleOpacity: 0.45

    // --------------------------------------------------------------- spacing
    readonly property int spaceXs: 4
    readonly property int spaceSm: 8
    readonly property int spaceMd: 12
    readonly property int spaceLg: 18
    readonly property int spaceXl: 24
    readonly property int spaceXxl: 32
    readonly property int xs: spaceXs
    readonly property int sm: spaceSm
    readonly property int md: spaceMd
    readonly property int lg: spaceLg
    readonly property int xl: spaceXl
    readonly property int gapHeader: 14       // orb <-> title <-> controls
    readonly property int gapChip: 8
    readonly property int gapPanel: 10
    readonly property int padCard: 20         // card horizontal padding
    readonly property int padCardTop: 18
    readonly property int padCardBottom: 16
    readonly property int padPanel: 14

    // ----------------------------------------------------------------- radii
    readonly property int radiusXs: 6
    readonly property int radiusSm: 10
    readonly property int radiusMd: 14
    readonly property int radiusLg: 18
    readonly property int radiusCard: 24
    readonly property int radiusXl: 28
    readonly property int radiusPill: 999
    readonly property int radiusOrb: 32

    // ------------------------------------------------------------------ type
    // System font stack. QML has no font.families list property (verified
    // Qt 6.12: assigning it fails to load); a comma-separated font.family
    // resolves through the stack, and frontend/main.py also sets the same
    // stack via QFont.setFamilies for QtWidgets/Controls fallbacks.
    readonly property string fontFamily: "Inter, Ubuntu, Noto Sans, sans-serif"
    readonly property var fontFamilies: ["Inter", "Ubuntu", "Noto Sans", "sans-serif"]
    readonly property string fontFamilyFallback: "Noto Sans"
    readonly property string fontMono: "JetBrains Mono, DejaVu Sans Mono, monospace"
    readonly property int fontXs: 11
    readonly property int fontSm: 12
    readonly property int fontMd: 13
    readonly property int fontLg: 15
    readonly property int fontXl: 17
    readonly property int fontTitle: 22
    readonly property int fontDisplay: 22
    readonly property int fontWeightNormal: 400
    readonly property int fontWeightMedium: 500
    readonly property int fontWeightSemiBold: 600
    readonly property int fontWeightBold: 700
    readonly property real letterSpacingStatus: 0.4
    readonly property real letterSpacingLabel: 1.1

    // ------------------------------------------------------------ dimensions
    // Compact card 560x190; window adds cardMargin on every side so the
    // violet shadow/glow is not clipped by the frameless window.
    readonly property int cardWidth: 560
    readonly property int cardHeight: 190
    readonly property int cardMargin: 10
    readonly property int windowWidth: cardWidth + cardMargin * 2        // 580
    readonly property int windowHeightCompact: cardHeight + cardMargin * 2 // 210
    readonly property int windowHeightExpanded: 560
    readonly property int borderWidth: 1
    readonly property int borderWidthStrong: 2
    readonly property int hairline: 1
    readonly property int iconSm: 14
    readonly property int iconMd: 16
    readonly property int iconLg: 20
    readonly property int iconXl: 28
    readonly property int controlHeight: 34
    readonly property int fieldHeight: 36
    readonly property int chipHeight: 34
    readonly property int iconButtonSize: 32
    readonly property int segHeight: 26
    readonly property int segPad: 3
    readonly property int orbSize: 64
    readonly property int skullSize: 42
    readonly property int statusDot: 10
    readonly property int waveHeight: 40
    readonly property int waveBars: 46
    readonly property int waveBarWidth: 3
    readonly property int waveBarSpacing: 3
    readonly property int waveBarMin: 5
    readonly property int waveBarMax: 38
    readonly property int dropHeight: 76
    readonly property int progressHeight: 6
    readonly property int sliderTrack: 5
    readonly property int sliderHandle: 18
    readonly property int checkBox: 20
    readonly property int scrollBarWidth: 5

    // ------------------------------------------------------- dynamic island
    // Window = island size + islandMargin on every side (glow not clipped).
    readonly property int islandMargin: 16
    readonly property int islandIdleW: 420
    readonly property int islandIdleH: 64
    readonly property int islandEventW: 464
    readonly property int islandEventH: 116
    readonly property int islandEventShortH: 88
    readonly property int islandSystemW: 420
    readonly property int islandSystemH: 100
    readonly property int islandPermissionW: 484
    readonly property int islandPermissionH: 156
    // Exact permission detail gets more lines than ordinary islands:
    // the approved text must be fully readable, never elided away.
    readonly property int islandDetailLines: 2
    readonly property int islandDetailLinesPermission: 3
    readonly property int dragThreshold: 6   // px before pill drag starts
    readonly property int islandErrorW: 484
    readonly property int islandErrorH: 104
    readonly property int islandStatusW: 464
    readonly property int islandStatusH: 448
    readonly property int islandStatusTrayH: 524  // + fallback actions, no tray
    readonly property int islandRadiusIdle: 32
    readonly property int islandRadiusEvent: 28
    readonly property int islandPadH: 18
    readonly property int islandPadV: 14
    readonly property int islandOrb: 44
    readonly property int islandSkull: 30
    readonly property int islandIconBadge: 44
    readonly property int islandIcon: 22
    readonly property int islandWaveBars: 18
    readonly property int islandWaveH: 26
    readonly property int islandBtnH: 36
    readonly property int islandTinyBtn: 30
    readonly property int islandProgressH: 5
    readonly property color islandBgTop: "#241c3a"
    readonly property color islandBgBottom: "#120e1f"
    readonly property color islandBorder: "#408b5cf6"
    readonly property color badgeWeb: "#2638bdf8"
    readonly property color badgeFile: "#26a78bfa"
    readonly property color badgeApp: "#2634d399"
    readonly property color badgeSystem: "#26fbbf24"
    readonly property color badgeDanger: "#33f87171"
    readonly property color badgeNeutral: "#1cffffff"

    // ------------------------------------------------------------- animation
    // MOTION TOKENS ONLY (ui-skills: transitions-dev/polish, animate-ui,
    // animation-systems). No ad-hoc durations anywhere in QML.
    property bool reducedMotion: false   // toggle: durations collapse to 0
    readonly property int motionStagger: reducedMotion ? 0 : 40
    readonly property int motionMicro: reducedMotion ? 0 : 80
    readonly property int motionQuick: reducedMotion ? 0 : 150   // close / hover
    readonly property int motionExit: reducedMotion ? 0 : 100    // overlay exit
    readonly property int motionFast: reducedMotion ? 0 : 250    // open
    readonly property int motionMedium: reducedMotion ? 0 : 350
    readonly property int motionSlow: reducedMotion ? 0 : 400    // panel expand
    readonly property int motionPulse: reducedMotion ? 0 : 520   // orb breathing
    readonly property int motionWave: reducedMotion ? 0 : 380    // waveform bars
    readonly property int toastMs: 2600
    readonly property int durationInstant: motionMicro
    readonly property int durationFast: motionQuick
    readonly property int durationNormal: motionFast
    readonly property int durationSlow: motionMedium
    readonly property int durationPanel: motionSlow
    readonly property int durationPulse: motionPulse
    readonly property int durationWave: motionWave
    readonly property int animFast: motionQuick
    readonly property int animNormal: motionFast
    readonly property int animSlow: motionMedium
    readonly property real scaleModalFrom: 0.96
    readonly property real scaleTooltipFrom: 0.98
    readonly property real scalePress: 0.97
    readonly property real scaleHover: 1.03
    readonly property int risePx: 16
    readonly property var curveSmoothOut: [0.22, 1, 0.36, 1, 1, 1]   // panels
    readonly property var curveBounce: [0.34, 1.36, 0.64, 1, 1, 1]   // badge pop only
    readonly property var curveEaseOutFluid: [0.32, 0.72, 0, 1, 1, 1]
    readonly property int easeLinear: 0
    readonly property int easeOutCubic: 6
    readonly property int easeInOutSine: 19
    readonly property int easeOutQuart: 10
    readonly property int easeOutBack: 34
    // Island expand/shrink: spring-ish overshoot, opacity+transform crossfade.
    readonly property int motionIsland: reducedMotion ? 0 : 440
    readonly property int motionIslandShrink: reducedMotion ? 0 : 340
    readonly property int motionCrossfade: reducedMotion ? 0 : 180
    readonly property int motionShake: reducedMotion ? 0 : 70
    readonly property int motionSpin: reducedMotion ? 0 : 900
    readonly property int motionWaveTick: 90
    readonly property int motionGlowPulse: reducedMotion ? 0 : 1400
    readonly property int motionShimmer: reducedMotion ? 0 : 1200
    readonly property int motionCheckPop: reducedMotion ? 0 : 320
    readonly property int motionRise: reducedMotion ? 0 : 260
    readonly property int riseSmallPx: 8
    readonly property real glowPulseMin: 0.35
    readonly property real glowPulseMax: 0.75
    readonly property int countdownRing: 52
    readonly property int countdownStroke: 3
    readonly property int queueBadgeH: 20
    readonly property int metaChipH: 20
    readonly property int shakePx: 7
    readonly property var curveSpring: [0.34, 1.18, 0.64, 1, 1, 1]
    readonly property var curveSpringSoft: [0.3, 1.08, 0.6, 1, 1, 1]
    readonly property int easeStandard: easeOutCubic
    readonly property int easeEmphasized: easeOutQuart
    readonly property int easePulse: easeInOutSine
}
