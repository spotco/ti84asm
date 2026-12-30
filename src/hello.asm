.nolist
#include "ti83plus.inc"
.list

.org userMem - 2
    .db t2ByteTok, tAsmCmp

    bcall(_ClrLCDFull)
    ld hl, 0
    ld (CurRow), hl
    ld hl, msg_hello
    bcall(_PutS)
    bcall(_NewLine)
    ld hl, msg_prompt
    bcall(_PutS)
    bcall(_GetKey)
    bcall(_ClrLCDFull)
    ret

msg_hello:
    .db "HELLO TI-84+ SE!", 0
msg_prompt:
    .db "PRESS ANY KEY...", 0
