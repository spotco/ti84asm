.nolist
#include "ti83plus.inc"
.list

.org userMem - 2
    .db t2ByteTok, tAsmCmp

    set apdAble, (iy+apdFlags)
    set apdRunning, (iy+apdFlags)
    ld hl, msg_on
    bcall(_PutS)
    bcall(_NewLine)
    ret

msg_on:
    .db "APD ON", 0
