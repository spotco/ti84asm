; ============================================================================
; HYPERFLUX - 3-Scene 15 MHz Z80 Demoscene Screensaver for TI-84 Plus SE
;   Scene 0: 4D Rotating Tesseract (Hypercube) + 3D Warp Starfield
;   Scene 1: 3D Twisting Curving Wireframe Warp Tunnel + Starfield
;   Scene 2: Full-Screen 96x64 4x4 Bayer-Dithered Swirling Liquid Plasma
;
; Controls:
;   LEFT / RIGHT : Switch scene immediately
;   UP           : Toggle inverted dark/light video mode
;   DOWN         : Toggle auto-cycle pause
;   CLEAR / MODE : Exit cleanly back to TI-OS
; ============================================================================

.nolist
#include "ti83plus.inc"
.list

; --- Scratch RAM layout (all inside TI-OS saveSScreen & appBackUpScreen) ---
varsBase    = saveSScreen       ; $86EC
sceneId     = varsBase + 0      ; 0=Tesseract, 1=Tunnel, 2=Plasma
invertMask  = varsBase + 1      ; $00=normal, $FF=inverted
autoPause   = varsBase + 2      ; 0=auto-cycle, 1=paused
prevArrows  = varsBase + 3      ; debounced arrow key bits
frameLo     = varsBase + 4      ; 16-bit frame counter (low)
frameHi     = varsBase + 5      ; 16-bit frame counter (high)
sceneTimer  = varsBase + 6      ; frames remaining in current scene (word)
angA        = varsBase + 8      ; XW 4D rotation angle
angB        = varsBase + 9      ; XZ 3D rotation angle
angC        = varsBase + 10     ; YZ 3D rotation angle
angD        = varsBase + 11     ; extra animation phase
rngSeed     = varsBase + 12     ; 16-bit LFSR RNG state
vX          = varsBase + 14     ; scratch vertex coords (signed 8-bit)
vY          = varsBase + 15
vZ          = varsBase + 16
vW          = varsBase + 17
sinA        = varsBase + 18
cosA        = varsBase + 19
sinB        = varsBase + 20
cosB        = varsBase + 21
sinC        = varsBase + 22
cosC        = varsBase + 23
lDX         = varsBase + 24     ; Bresenham scratch
lDY         = varsBase + 25
lSX         = varsBase + 26
lSY         = varsBase + 27
lineCurX    = varsBase + 28
lineCurY    = varsBase + 29
tunPhase    = varsBase + 30     ; tunnel forward scroll phase (0..127)
tunCx       = varsBase + 31
tunCy       = varsBase + 32
tunR        = varsBase + 33
tunTw       = varsBase + 34
plYVal      = varsBase + 35
plRow       = varsBase + 36
plB0        = varsBase + 37
plB1        = varsBase + 38
plB2        = varsBase + 39
plB3        = varsBase + 40
edgeBit     = varsBase + 41
vertIdx     = varsBase + 42

starsBuf    = saveSScreen + $34 ; 32 stars * 3 bytes = 96 bytes ($8720..$877F)
NUM_STARS   = 32
projPts     = saveSScreen + $94 ; 16 verts * 2 bytes = 32 bytes ($8780..$879F)
tunPts      = saveSScreen + $B4 ; 8 rings * 8 verts * 2 = 128 bytes ($87A0..$881F)
tunDepths   = saveSScreen + $134 ; 8 bytes ($8820..$8827)

; Page-aligned fast tables inside appBackUpScreen ($9872..$9B71)
sinPage     = $9900             ; 256-byte aligned signed sine table
xBufPage    = $9A00             ; 96 bytes ($9A00..$9A5F) plasma x-wave
dBufPage    = $9A60             ; 160 bytes ($9A60..$9AFF) plasma diag-wave

SCENE_DUR   = 220               ; frames per scene (~6-8s at 15 MHz)

.org userMem - 2
    .db t2ByteTok, tasmCmp

Start:
    di
    res apdAble, (iy+apdFlags)
    res apdRunning, (iy+apdFlags)

    ; Switch to 15 MHz on TI-83+ SE / TI-84+ / TI-84+ SE
    in a, ($02)
    rla
    jr nc, skipFastCpu
    ld a, 1
    out ($20), a
skipFastCpu:

    ; Copy 256-byte sine table to page-aligned $9900 for ultra-fast lookup
    ld hl, sinTableSrc
    ld de, sinPage
    ld bc, 256
    ldir

    ; Initialize state
    xor a
    ld (sceneId), a
    ld (autoPause), a
    ld (prevArrows), a
    ld (frameLo), a
    ld (frameHi), a
    ld (angA), a
    ld (angB), a
    ld (angC), a
    ld (angD), a
    ld (tunPhase), a
    ld a, $FF                   ; Start in sleek dark mode (bright lines on dark screen)
    ld (invertMask), a
    ld hl, SCENE_DUR
    ld (sceneTimer), hl
    ld hl, $ACE1
    ld (rngSeed), hl

    call initStars

; ============================================================================
; MAIN LOOP
; ============================================================================
MainLoop:
    ; Check CLEAR (group $FD, bit 6) or MODE (group $BF, bit 6) to exit
    ld a, $FF
    out ($01), a
    ld a, $FD
    out ($01), a
    ex (sp), hl
    ex (sp), hl
    in a, ($01)
    bit 6, a
    jp z, ExitClean

    ld a, $FF
    out ($01), a
    ld a, $BF
    out ($01), a
    ex (sp), hl
    ex (sp), hl
    in a, ($01)
    bit 6, a
    jp z, ExitClean

    ; Check arrow keys (group $FE: bit0=Down, bit1=Left, bit2=Right, bit3=Up)
    ld a, $FF
    out ($01), a
    ld a, $FE
    out ($01), a
    ex (sp), hl
    ex (sp), hl
    in a, ($01)
    cpl
    and $0F
    ld b, a                     ; B = currently pressed arrow bits
    ld a, (prevArrows)
    cpl
    and b                       ; A = newly pressed edge bits
    ld c, a
    ld a, b
    ld (prevArrows), a

    ; RIGHT (bit 2): next scene
    bit 2, c
    jr z, chkLeft
    call nextScene
    jr afterKeys
chkLeft:
    ; LEFT (bit 1): previous scene
    bit 1, c
    jr z, chkUp
    ld a, (sceneId)
    dec a
    cp $FF
    jr nz, leftOk
    ld a, 2
leftOk:
    ld (sceneId), a
    ld hl, SCENE_DUR
    ld (sceneTimer), hl
    jr afterKeys
chkUp:
    ; UP (bit 3): toggle invert mode
    bit 3, c
    jr z, chkDown
    ld a, (invertMask)
    cpl
    ld (invertMask), a
    jr afterKeys
chkDown:
    ; DOWN (bit 0): toggle auto-cycle pause
    bit 0, c
    jr z, afterKeys
    ld a, (autoPause)
    xor 1
    ld (autoPause), a
afterKeys:

    ; Auto-cycle timer
    ld a, (autoPause)
    or a
    jr nz, skipTimer
    ld hl, (sceneTimer)
    dec hl
    ld (sceneTimer), hl
    ld a, h
    or l
    jr nz, skipTimer
    call nextScene
skipTimer:

    ; Advance animation counters
    ld hl, (frameLo)
    inc hl
    ld (frameLo), hl

    ld a, (angA)
    add a, 2
    ld (angA), a
    ld a, (angB)
    add a, 2
    ld (angB), a
    ld a, (angC)
    add a, 1
    ld (angC), a
    ld a, (angD)
    add a, 3
    ld (angD), a

    ; Dispatch current scene
    ld a, (sceneId)
    or a
    jr nz, notScene0
    call renderTesseract
    jr doFlip
notScene0:
    dec a
    jr nz, notScene1
    call renderTunnel
    jr doFlip
notScene1:
    call renderPlasma

doFlip:
    call fastCopy
    ; Smooth LCD pacing (~28-32 FPS at 15 MHz to avoid passive-LCD ghosting)
    ld bc, 8500
paceLoop:
    dec bc
    ld a, b
    or c
    jr nz, paceLoop
    jp MainLoop

nextScene:
    ld a, (sceneId)
    inc a
    cp 3
    jr c, nsOk
    xor a
nsOk:
    ld (sceneId), a
    ld hl, SCENE_DUR
    ld (sceneTimer), hl
    ret

; ============================================================================
; CLEAN EXIT
; ============================================================================
ExitClean:
    ; Wait until CLEAR & MODE are released
waitRelease:
    ld a, $FF
    out ($01), a
    ld a, $FD
    out ($01), a
    ex (sp), hl
    ex (sp), hl
    in a, ($01)
    bit 6, a
    jr z, waitRelease

    ; Clear framebuffer & LCD
    call clearBuf
    xor a
    ld (invertMask), a
    call fastCopy

    ; Restore 6 MHz CPU speed
    in a, ($02)
    rla
    jr nc, skipSlowCpu
    xor a
    out ($20), a
skipSlowCpu:

    ; Restore LCD X-increment mode and re-enable interrupts
    call lcdWait
    ld a, $05
    out ($10), a
    set apdAble, (iy+apdFlags)
    ei
    bcall(_ClrLCDFull)
    ld hl, 0
    ld (curRow), hl
    ret

; ============================================================================
; SCENE 0: 4D ROTATING TESSERACT (HYPERCUBE) + 3D STARFIELD
; ============================================================================
renderTesseract:
    call clearBuf
    call updateDrawStars

    ; Preload sin/cos for angles A (XW), B (XZ), C (YZ)
    ld h, sinPage >> 8
    ld a, (angA)
    ld l, a
    ld a, (hl)
    ld (sinA), a
    ld a, l
    add a, 64
    ld l, a
    ld a, (hl)
    ld (cosA), a

    ld a, (angB)
    ld l, a
    ld a, (hl)
    ld (sinB), a
    ld a, l
    add a, 64
    ld l, a
    ld a, (hl)
    ld (cosB), a

    ld a, (angC)
    ld l, a
    ld a, (hl)
    ld (sinC), a
    ld a, l
    add a, 64
    ld l, a
    ld a, (hl)
    ld (cosC), a

    ; Project all 16 vertices (idx = 0..15)
    xor a
    ld (vertIdx), a
    ld ix, projPts
tessVertLoop:
    ld a, (vertIdx)
    ; Bit 0 -> X, Bit 1 -> Y, Bit 2 -> Z, Bit 3 -> W in {-28, +28}
    ld b, 28
    bit 0, a
    jr nz, tvXpos
    ld b, -28
tvXpos:
    ld c, 28
    bit 1, a
    jr nz, tvYpos
    ld c, -28
tvYpos:
    ld d, 28
    bit 2, a
    jr nz, tvZpos
    ld d, -28
tvZpos:
    ld e, 28
    bit 3, a
    jr nz, tvWpos
    ld e, -28
tvWpos:
    ld a, b
    ld (vX), a
    ld a, c
    ld (vY), a
    ld a, d
    ld (vZ), a
    ld a, e
    ld (vW), a

    ; 1) Rotate (vX, vW) by angA (4D XW rotation!)
    ld a, (vX)
    ld b, a
    ld a, (vW)
    ld c, a
    ld a, (sinA)
    ld d, a
    ld a, (cosA)
    ld e, a
    call rotPair                ; returns new B, C
    ld a, b
    ld (vX), a
    ld a, c
    ld (vW), a

    ; 2) Rotate (vX, vZ) by angB (3D XZ spin)
    ld a, (vX)
    ld b, a
    ld a, (vZ)
    ld c, a
    ld a, (sinB)
    ld d, a
    ld a, (cosB)
    ld e, a
    call rotPair
    ld a, b
    ld (vX), a
    ld a, c
    ld (vZ), a

    ; 3) Rotate (vY, vZ) by angC (3D YZ tumble)
    ld a, (vY)
    ld b, a
    ld a, (vZ)
    ld c, a
    ld a, (sinC)
    ld d, a
    ld a, (cosC)
    ld e, a
    call rotPair
    ld a, b
    ld (vY), a
    ld a, c
    ld (vZ), a

    ; 4) 4D -> 3D perspective using inv4Table[(vW + 128) >> 1]
    ld a, (vW)
    add a, 128
    srl a
    ld e, a
    ld d, 0
    ld hl, inv4Table
    add hl, de
    ld e, (hl)                  ; E = k4 (unsigned)
    push de
    ld a, (vX)
    ld d, a
    call mulS8U8_128
    ld (vX), a
    pop de
    push de
    ld a, (vY)
    ld d, a
    call mulS8U8_128
    ld (vY), a
    pop de
    ld a, (vZ)
    ld d, a
    call mulS8U8_128
    ld (vZ), a

    ; 5) 3D -> 2D perspective using inv3Table[(vZ + 128) >> 1]
    add a, 128
    srl a
    ld e, a
    ld d, 0
    ld hl, inv3Table
    add hl, de
    ld e, (hl)                  ; E = k3 (unsigned)
    push de
    ld a, (vX)
    ld d, a
    call mulS8U8_128
    add a, 48                   ; screen center X = 48
    ld (ix+0), a
    pop de
    ld a, (vY)
    ld d, a
    call mulS8U8_128
    add a, 32                   ; screen center Y = 32
    ld (ix+1), a

    ; Draw crisp 2x2 vertex accent dot on each hypercube corner
    ld b, (ix+0)
    ld c, (ix+1)
    call plotDot2x2

    inc ix
    inc ix
    ld a, (vertIdx)
    inc a
    ld (vertIdx), a
    cp 16
    jp nz, tessVertLoop

    ; Draw all 32 edges of the 4D hypercube (pairs differing in 1 bit)
    ld a, 1
    ld (edgeBit), a
tessBitLoop:
    xor a
    ld (vertIdx), a
tessEdgeLoop:
    ld a, (vertIdx)
    ld b, a
    ld a, (edgeBit)
    and b
    jr nz, tessSkipEdge         ; draw each undirected edge once (when bit == 0)

    ; Vertex 0 = B, Vertex 1 = B | edgeBit
    ld a, (edgeBit)
    or b
    ld c, a

    ; Fetch (x0, y0)
    ld l, b
    ld h, 0
    add hl, hl
    ld de, projPts
    add hl, de
    ld b, (hl)
    inc hl
    ld e, (hl)                  ; E = y0 temp

    ; Fetch (x1, y1)
    push bc
    push de
    ld l, c
    ld h, 0
    add hl, hl
    ld de, projPts
    add hl, de
    ld d, (hl)                  ; D = x1
    inc hl
    ld a, (hl)                  ; A = y1
    pop hl                      ; L = y0
    pop bc                      ; B = x0
    ld c, l                     ; C = y0
    ld e, a                     ; E = y1
    call drawLine

tessSkipEdge:
    ld a, (vertIdx)
    inc a
    ld (vertIdx), a
    cp 16
    jr nz, tessEdgeLoop

    ld a, (edgeBit)
    add a, a
    ld (edgeBit), a
    cp 16
    jr nz, tessBitLoop
    ret

; ============================================================================
; SCENE 1: 3D TWISTING CURVING WIREFRAME WARP TUNNEL + STARFIELD
; ============================================================================
renderTunnel:
    call clearBuf
    call updateDrawStars

    ; Advance tunnel scroll phase (0..127)
    ld a, (tunPhase)
    add a, 3
    and $7F
    ld (tunPhase), a

    ; Compute 8 rings (r = 0..7), each with 8 octagon vertices
    xor a
    ld (vertIdx), a             ; ring index r = 0..7
    ld ix, tunPts
tunRingLoop:
    ld a, (vertIdx)
    add a, a
    add a, a
    add a, a
    add a, a                    ; r * 16
    ld b, a
    ld a, (tunPhase)
    ld c, a
    ld a, b
    sub c
    and $7F                     ; depth z in 0..127 (0=closest, 127=farthest)
    ld b, a

    ; Save depth in tunDepths[r]
    ld a, (vertIdx)
    ld e, a
    ld d, 0
    ld hl, tunDepths
    add hl, de
    ld (hl), b

    ; Lookup ring radius from tunRadTable[z]
    ld e, b
    ld d, 0
    ld hl, tunRadTable
    add hl, de
    ld a, (hl)
    ld (tunR), a

    ; Ring center sways more when deeper: cx = 48 + (sin(z*2 + angA) * z) >> 10
    ld a, b
    add a, a
    ld c, a
    ld a, (angA)
    add a, c
    ld h, sinPage >> 8
    ld l, a
    ld d, (hl)                  ; signed sin
    ld e, b                     ; unsigned z (0..127)
    call mulS8U8_128            ; (sin * z) >> 7 (range -127..+127)
    sra a
    sra a                       ; range -31..+31
    add a, 48
    ld (tunCx), a

    ; cy = 32 + (cos(z*2 + angB) * z) >> 10
    ld a, b
    add a, a
    ld c, a
    ld a, (angB)
    add a, c
    add a, 64
    ld h, sinPage >> 8
    ld l, a
    ld d, (hl)
    ld e, b
    call mulS8U8_128
    sra a
    sra a
    sra a                       ; range -15..+15
    add a, 32
    ld (tunCy), a

    ; Ring twist angle = (sin(angC) >> 1) + (z >> 1)
    ld h, sinPage >> 8
    ld a, (angC)
    ld l, a
    ld a, (hl)
    sra a
    ld c, a
    ld a, b
    srl a
    add a, c
    ld (tunTw), a

    ; Compute 8 vertices around octagon (step = 32 = 45 degrees)
    ld b, 8
    ld a, (tunTw)
    ld c, a                     ; C = angle
tunVertLoop:
    push bc
    ; vx = tunCx + (cos(angle) * tunR) >> 7
    ld h, sinPage >> 8
    ld a, c
    add a, 64
    ld l, a
    ld d, (hl)
    ld a, (tunR)
    ld e, a
    call mulS8U8_128
    ld b, a
    ld a, (tunCx)
    add a, b
    ld (ix+0), a

    ; vy = tunCy + (sin(angle) * tunR) >> 7
    pop bc
    push bc
    ld h, sinPage >> 8
    ld l, c
    ld d, (hl)
    ld a, (tunR)
    ld e, a
    call mulS8U8_128
    ; Slight vertical aspect squish (3/4) so tunnel looks circular
    ld b, a
    sra a
    sra a
    ld c, a
    ld a, b
    sub c
    ld b, a
    ld a, (tunCy)
    add a, b
    ld (ix+1), a

    inc ix
    inc ix
    pop bc
    ld a, c
    add a, 32
    ld c, a
    djnz tunVertLoop

    ld a, (vertIdx)
    inc a
    ld (vertIdx), a
    cp 8
    jp nz, tunRingLoop

    ; Draw each octagon ring + longitudinal ribs to next deeper ring
    xor a
    ld (vertIdx), a             ; r = 0..7
tunDrawRing:
    ld a, (vertIdx)
    ; Base pointer for ring r = tunPts + r * 16
    add a, a
    add a, a
    add a, a
    add a, a
    ld e, a
    ld d, 0
    ld hl, tunPts
    add hl, de
    push hl                     ; save ring r ptr

    ; Draw 8 octagon edges for ring r
    ld b, 8
    xor a                       ; A = vertex k = 0..7
tunOctLoop:
    push bc
    push af
    ; ptr0 = ringBase + k*2
    add a, a
    ld e, a
    ld d, 0
    pop af
    push af
    ; Get ringBase from stack (+4 bytes up)
    ld ix, 0
    add ix, sp
    ld l, (ix+4)
    ld h, (ix+5)
    push hl                     ; save ringBase
    add hl, de
    ld b, (hl)                  ; x0
    inc hl
    ld c, (hl)                  ; y0
    pop hl                      ; ringBase

    ; k_next = (k + 1) & 7
    inc a
    and 7
    add a, a
    ld e, a
    ld d, 0
    add hl, de
    ld d, (hl)                  ; x1
    inc hl
    ld e, (hl)                  ; y1
    call drawLine

    pop af
    inc a
    pop bc
    djnz tunOctLoop
    pop hl                      ; discard ringBase

    ; Connect ring r to ring r_next = (r + 1) & 7 ONLY if tunDepths[r_next] > tunDepths[r]
    ld a, (vertIdx)
    ld e, a
    ld d, 0
    ld hl, tunDepths
    add hl, de
    ld b, (hl)                  ; depth[r]
    ld a, (vertIdx)
    inc a
    and 7
    ld e, a
    ld d, 0
    ld hl, tunDepths
    add hl, de
    ld a, (hl)                  ; depth[r_next]
    cp b
    jr c, tunSkipRibs           ; skip wrap-around seam!
    jr z, tunSkipRibs

    ; Draw 8 longitudinal ribs between ring r and ring r_next
    ld a, (vertIdx)
    add a, a
    add a, a
    add a, a
    add a, a
    ld e, a
    ld d, 0
    ld hl, tunPts
    add hl, de                  ; HL = ptr to ring r

    ld a, (vertIdx)
    inc a
    and 7
    add a, a
    add a, a
    add a, a
    add a, a
    ld e, a
    ld d, 0
    ld ix, tunPts
    add ix, de                  ; IX = ptr to ring r_next

    ld b, 8
tunRibLoop:
    push bc
    push hl
    push ix
    ld b, (hl)                  ; x0
    inc hl
    ld c, (hl)                  ; y0
    ld d, (ix+0)                ; x1
    ld e, (ix+1)                ; y1
    call drawLine
    pop ix
    pop hl
    inc hl
    inc hl
    inc ix
    inc ix
    pop bc
    djnz tunRibLoop

tunSkipRibs:
    ld a, (vertIdx)
    inc a
    ld (vertIdx), a
    cp 8
    jp nz, tunDrawRing
    ret

; ============================================================================
; SCENE 2: FULL-SCREEN 96x64 4x4 BAYER-DITHERED SWIRLING LIQUID PLASMA
; ============================================================================
renderPlasma:
    ; 1) Precompute xBuf[0..95] = (sin(x*3 + angA) >> 3) + (sin(x*5 - angB) >> 3)
    ld de, xBufPage
    ld a, (angA)
    ld b, a                     ; B = phase1
    ld a, (angB)
    neg
    ld c, a                     ; C = phase2
    ld h, sinPage >> 8
    ld a, 96
plXLoop:
    ex af, af'
    ld l, b
    ld a, (hl)
    sra a
    sra a
    sra a
    ld l, c
    ld l, (hl)
    sra l
    sra l
    sra l
    add a, l
    ld (de), a
    inc de
    ld a, b
    add a, 3
    ld b, a
    ld a, c
    add a, 5
    ld c, a
    ex af, af'
    dec a
    jr nz, plXLoop

    ; 2) Precompute dBuf[0..159] = sin(k*3 + angD) >> 2
    ld de, dBufPage
    ld a, (angD)
    ld b, a
    ld h, sinPage >> 8
    ld c, 160
plDLoop:
    ld l, b
    ld a, (hl)
    sra a
    sra a
    ld (de), a
    inc de
    ld a, b
    add a, 3
    ld b, a
    dec c
    jr nz, plDLoop

    ; 3) Render all 64 rows directly into plotSScreen (12 bytes/row = 96 px)
    ld ix, plotSScreen
    xor a
    ld (plRow), a
plRowLoop:
    ld a, (plRow)
    ld b, a                     ; B = y

    ; yVal = 128 + (sin(y*4 + angB) >> 3) + (sin(y*6 - angA) >> 3)
    ld h, sinPage >> 8
    add a, a
    add a, a                    ; y*4
    ld c, a
    ld a, (angB)
    add a, c
    ld l, a
    ld a, (hl)
    sra a
    sra a
    sra a
    ld d, a

    ld a, b
    add a, a                    ; y*2
    ld c, a
    add a, a                    ; y*4
    add a, c                    ; y*6
    ld c, a
    ld a, (angA)
    neg
    add a, c
    ld l, a
    ld a, (hl)
    sra a
    sra a
    sra a
    add a, d
    add a, 128
    ld (plYVal), a

    ; Load 4 Bayer thresholds for row (y & 3)
    ld a, b
    and 3
    add a, a
    add a, a
    ld e, a
    ld d, 0
    ld hl, bayer4x4
    add hl, de
    ld a, (hl)
    ld (plB0), a
    inc hl
    ld a, (hl)
    ld (plB1), a
    inc hl
    ld a, (hl)
    ld (plB2), a
    inc hl
    ld a, (hl)
    ld (plB3), a

    ; Setup pointers: HL = xBufPage (x=0), DE = dBufPage + y
    ld hl, xBufPage
    ld e, b
    ld d, 0
    push hl
    ld hl, dBufPage
    add hl, de
    ex de, hl                   ; DE = dBufPage + y
    pop hl                      ; HL = xBufPage

    ld a, (plYVal)
    ld b, a                     ; B = yVal (constant across row!)
    ld a, 12                    ; 12 bytes = 96 pixels
plByteLoop:
    ex af, af'
    ld c, 0                     ; C = output pixel byte

    ; Pixel 0 (Bayer col 0)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB0
    cp (hl)                     ; carry set if val < thresh -> invert so brighter = 1
    exx
    rl c

    ; Pixel 1 (Bayer col 1)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB1
    cp (hl)
    exx
    rl c

    ; Pixel 2 (Bayer col 2)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB2
    cp (hl)
    exx
    rl c

    ; Pixel 3 (Bayer col 3)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB3
    cp (hl)
    exx
    rl c

    ; Pixel 4 (Bayer col 0)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB0
    cp (hl)
    exx
    rl c

    ; Pixel 5 (Bayer col 1)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB1
    cp (hl)
    exx
    rl c

    ; Pixel 6 (Bayer col 2)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB2
    cp (hl)
    exx
    rl c

    ; Pixel 7 (Bayer col 3)
    ld a, (de)
    add a, (hl)
    add a, b
    inc hl
    inc de
    exx
    ld hl, plB3
    cp (hl)
    exx
    rl c

    ld (ix+0), c
    inc ix

    ex af, af'
    dec a
    jr nz, plByteLoop

    ld a, (plRow)
    inc a
    ld (plRow), a
    cp 64
    jp nz, plRowLoop
    ret

; 4x4 Ordered Bayer matrix scaled into [68..188]
bayer4x4:
    .db  68, 132,  84, 148
    .db 164, 100, 180, 116
    .db  92, 156,  76, 140
    .db 188, 124, 172, 108

; ============================================================================
; 3D WARP STARFIELD (32 stars flying toward viewer)
; ============================================================================
initStars:
    ld ix, starsBuf
    ld b, NUM_STARS
initStarLoop:
    push bc
    call respawnStar
    ; Spread initial Z across 8..63
    call nextRand
    and 55
    add a, 8
    ld (ix+2), a
    inc ix
    inc ix
    inc ix
    pop bc
    djnz initStarLoop
    ret

respawnStar:
    call nextRand
    sra a                       ; signed -64..+63
    ld (ix+0), a
    call nextRand
    sra a
    sra a                       ; signed -32..+31
    ld (ix+1), a
    ld (ix+2), 63               ; far depth
    ret

updateDrawStars:
    ld ix, starsBuf
    ld b, NUM_STARS
starLoop:
    push bc
    ld a, (ix+2)
    sub 2
    cp 8
    jr nc, starAlive
    call respawnStar
    ld a, (ix+2)
starAlive:
    ld (ix+2), a

    ; Lookup invStarTable[z]
    ld e, a
    ld d, 0
    ld hl, invStarTable
    add hl, de
    ld e, (hl)                  ; E = invZ

    ; sx = 48 + (x * invZ) >> 7
    push de
    ld d, (ix+0)
    call mulS8U8_128
    add a, 48
    ld b, a
    pop de

    ; sy = 32 + (y * invZ) >> 7
    push bc
    ld d, (ix+1)
    call mulS8U8_128
    add a, 32
    pop bc
    ld c, a

    ; If offscreen, respawn star
    ld a, b
    cp 96
    jr nc, starResp
    ld a, c
    cp 64
    jr nc, starResp

    ; Close stars (z < 24) draw as bright 2x2; distant stars draw as 1px
    ld a, (ix+2)
    cp 24
    jr c, starBig
    call plotClip
    jr starNext
starBig:
    call plotDot2x2
    jr starNext
starResp:
    call respawnStar
starNext:
    inc ix
    inc ix
    inc ix
    pop bc
    djnz starLoop
    ret

; 16-bit Galois LFSR RNG -> returns pseudo-random byte in A
nextRand:
    ld hl, (rngSeed)
    srl h
    rr l
    jr nc, nrNoXor
    ld a, h
    xor $B4
    ld h, a
nrNoXor:
    ld (rngSeed), hl
    ld a, l
    xor h
    ret

; ============================================================================
; MATH HELPERS (ZERO-DIVISION 8-BIT FIXED POINT)
; ============================================================================

; rotPair: rotate signed (B, C) by sin=D, cos=E
;   B' = (B*cos - C*sin) >> 7
;   C' = (B*sin + C*cos) >> 7
rotPair:
    push bc
    push de
    ; B*cos
    ld d, b
    call mulS8S8_128            ; A = (B*E) >> 7
    pop de
    pop bc
    push af                     ; save B*cos
    push bc
    push de
    ; C*sin (D=sin, E=C)
    ld e, c
    call mulS8S8_128            ; A = (sin*C) >> 7
    ld l, a                     ; L = C*sin
    pop de
    pop bc
    pop af                      ; A = B*cos
    sub l
    push af                     ; save new B'

    ; B*sin (D=sin, E=B)
    push bc
    push de
    ld e, b
    call mulS8S8_128
    pop de
    pop bc
    push af                     ; save B*sin
    ; C*cos (D=C, E=cos)
    ld d, c
    call mulS8S8_128
    pop hl                      ; H = B*sin
    add a, h
    ld c, a                     ; C' = B*sin + C*cos
    pop af
    ld b, a                     ; B' = B*cos - C*sin
    ret

; mulS8S8_128: A = (signed D * signed E) >> 7
mulS8S8_128:
    ld a, d
    xor e
    push af                     ; bit 7 = result sign
    bit 7, d
    jr z, msDpos
    ld a, d
    neg
    ld d, a
msDpos:
    bit 7, e
    jr z, msEpos
    ld a, e
    neg
    ld e, a
msEpos:
    call mulU8U8_128
    pop af
    bit 7, a
    ld a, h
    ret z
    neg
    ret

; mulS8U8_128: A = (signed D * unsigned E) >> 7
mulS8U8_128:
    bit 7, d
    jr z, msuPos
    ld a, d
    neg
    ld d, a
    call mulU8U8_128
    ld a, h
    neg
    ret
msuPos:
    call mulU8U8_128
    ld a, h
    ret

; mulU8U8_128: H = (unsigned D * unsigned E) >> 7
; Destroys HL, B, A; preserves C
mulU8U8_128:
    ld h, d
    ld l, 0
    ld d, 0
    ld b, 8
muLoop:
    add hl, hl
    jr nc, muNoAdd
    add hl, de
muNoAdd:
    djnz muLoop
    add hl, hl                  ; shift left 1 -> H = (D*E) >> 7
    ret

; ============================================================================
; GRAPHICS PRIMITIVES (CLIPPED PIXEL, 2x2 DOT, BRESENHAM LINE, FASTCOPY)
; ============================================================================

clearBuf:
    ld hl, plotSScreen
    ld de, plotSScreen + 1
    ld bc, 767
    ld (hl), 0
    ldir
    ret

; plotDot2x2: draws a 2x2 dot at (B, C) with full clipping
plotDot2x2:
    push bc
    call plotClip
    inc b
    call plotClip
    inc c
    call plotClip
    dec b
    call plotClip
    pop bc
    ret

; plotClip: plots pixel (B=x, C=y) into plotSScreen if 0<=x<96 and 0<=y<64
; Preserves BC, DE, IX
plotClip:
    ld a, b
    cp 96
    ret nc
    ld a, c
    cp 64
    ret nc
    push de
    ; offset = y * 12 + (x >> 3)
    ld l, c
    ld h, 0
    add hl, hl                  ; y*2
    add hl, hl                  ; y*4
    ld d, h
    ld e, l
    add hl, hl                  ; y*8
    add hl, de                  ; y*12
    ld a, b
    srl a
    srl a
    srl a
    ld e, a
    ld d, 0
    add hl, de
    ld de, plotSScreen
    add hl, de
    ; bit mask = $80 >> (x & 7)
    ld a, b
    and 7
    ld e, a
    ld d, 0
    push hl
    ld hl, bitMaskTab
    add hl, de
    ld a, (hl)
    pop hl
    or (hl)
    ld (hl), a
    pop de
    ret

bitMaskTab:
    .db $80, $40, $20, $10, $08, $04, $02, $01

; drawLine: Clipped Bresenham line from signed (B=x0, C=y0) to signed (D=x1, E=y1)
drawLine:
    ld a, b
    ld (lineCurX), a
    ld a, c
    ld (lineCurY), a

    ; Save (x0,y0) and (x1,y1) cleanly: compute 16-bit signed dx = x1 - x0
    push bc
    push de
    ld a, d
    call signExtA               ; HL = sign_ext(x1)
    ex de, hl                   ; DE = x1
    ld a, b
    call signExtA               ; HL = sign_ext(x0)
    ex de, hl                   ; HL = x1, DE = x0
    or a
    sbc hl, de                  ; HL = x1 - x0
    bit 7, h
    jr z, dlDxPos
    ; dx < 0: negate HL, sx = -1
    xor a
    sub l
    ld (lDX), a
    ld a, $FF
    ld (lSX), a
    jr dlDoDy
dlDxPos:
    ld a, l
    ld (lDX), a
    ld a, 1
    ld (lSX), a

dlDoDy:
    pop de                      ; restore D=x1, E=y1
    pop bc                      ; restore B=x0, C=y0
    ld a, e
    call signExtA               ; HL = sign_ext(y1)
    ex de, hl                   ; DE = y1
    ld a, c
    call signExtA               ; HL = sign_ext(y0)
    ex de, hl                   ; HL = y1, DE = y0
    or a
    sbc hl, de                  ; HL = y1 - y0
    bit 7, h
    jr z, dlDyPos
    xor a
    sub l
    ld (lDY), a
    ld a, $FF
    ld (lSY), a
    jr dlChooseAxis
dlDyPos:
    ld a, l
    ld (lDY), a
    ld a, 1
    ld (lSY), a

dlChooseAxis:
    ld a, (lineCurX)
    ld b, a                     ; B = cur x
    ld a, (lineCurY)
    ld c, a                     ; C = cur y
    ld a, (lDX)
    ld d, a                     ; D = dx
    ld a, (lDY)
    ld e, a                     ; E = dy
    cp d
    jr c, dlXMajor              ; if dy < dx -> X-major
    jr z, dlXMajor              ; if dy == dx -> X-major

; --- Y-major loop (dy > dx) ---
dlYMajor:
    ld a, e                     ; err = dy >> 1
    srl a
    ld h, a                     ; H = err
    ld a, e
    inc a                       ; count = dy + 1 (if dy==255, cap cleanly)
    jr nz, dlYmCntOk
    ld a, 255
dlYmCntOk:
    ld l, a                     ; L = loop counter
dlYmLoop:
    push hl
    call plotClip
    pop hl
    ; y += sy
    ld a, (lSY)
    add a, c
    ld c, a
    ; err -= dx
    ld a, h
    sub d
    jr nc, dlYmNoStep
    add a, e                    ; err += dy
    ld h, a
    ld a, (lSX)
    add a, b
    ld b, a
    jr dlYmNext
dlYmNoStep:
    ld h, a
dlYmNext:
    dec l
    jr nz, dlYmLoop
    ret

; --- X-major loop (dx >= dy) ---
dlXMajor:
    ld a, d                     ; err = dx >> 1
    srl a
    ld h, a                     ; H = err
    ld a, d
    inc a                       ; count = dx + 1
    jr nz, dlXmCntOk
    ld a, 255
dlXmCntOk:
    ld l, a                     ; L = loop counter
dlXmLoop:
    push hl
    call plotClip
    pop hl
    ; x += sx
    ld a, (lSX)
    add a, b
    ld b, a
    ; err -= dy
    ld a, h
    sub e
    jr nc, dlXmNoStep
    add a, d                    ; err += dx
    ld h, a
    ld a, (lSY)
    add a, c
    ld c, a
    jr dlXmNext
dlXmNoStep:
    ld h, a
dlXmNext:
    dec l
    jr nz, dlXmLoop
    ret

; signExtA: HL = sign-extended 16-bit value of signed 8-bit A
signExtA:
    ld l, a
    rla
    sbc a, a
    ld h, a
    ret

; ============================================================================
; 15 MHz-SAFE FASTCOPY (plotSScreen -> T6A04 LCD with optional invertMask)
; ============================================================================
fastCopy:
    call lcdWait
    ld a, $05                   ; X auto-increment (vertical down column)
    out ($10), a

    ld a, (invertMask)
    ld e, a                     ; E = $00 normal or $FF dark mode
    ld hl, plotSScreen
    ld c, $20                   ; LCD column 0 ($20..$2B)
fcColLoop:
    call lcdWait
    ld a, $80                   ; row 0
    out ($10), a
    call lcdWait
    ld a, c
    out ($10), a

    push hl
    ld b, 64                    ; 64 rows down this column
    ld d, 0                     ; DE_step = 12 using IX/stack? Use push/pop or add hl,bc?
fcRowLoop:
    call lcdWait
    ld a, (hl)
    xor e
    out ($11), a
    ; HL += 12
    ld a, l
    add a, 12
    ld l, a
    jr nc, fcNoCarry
    inc h
fcNoCarry:
    djnz fcRowLoop

    pop hl
    inc hl                      ; next column byte in row 0
    inc c
    ld a, c
    cp $2C                      ; 12 columns ($20..$2B)
    jr nz, fcColLoop
    ret

; lcdWait: 15 MHz-safe T6A04 busy flag wait (preserves all registers)
lcdWait:
    push af
lwLoop:
    in a, ($10)
    rla
    jr c, lwLoop
    pop af
    ret

; ============================================================================
; LOOKUP TABLES
; ============================================================================
#include "saver_luts.inc"

