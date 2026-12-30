.nolist
#include "ti83plus.inc"
.list

.org userMem - 2
    .db t2ByteTok, tAsmCmp

    res apdAble, (iy+apdFlags)
    res apdRunning, (iy+apdFlags)
    ld hl, msg_off
    bcall(_PutS)
    bcall(_NewLine)
    ret

msg_off:
    .db "APD OFF", 0
