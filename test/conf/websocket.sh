# WebSocket listeners (cases/websocket.py). a.test has a plain port and, with
# TLS, a secure one; it allows two origins and trusts 127.0.0.0/8 as a proxy
# that says where the client really is. b.test has a plain port too, but
# trusts no proxy.
ports A_WS A_WSS B_WS
modules all WebSocket
listen a "wsport = [ $A_WS ]"
listen b "wsport = [ $B_WS ]"
conf a "[ websocket ]
    origins = [ 'https://web.example', 'https://*.allowed.example' ]
[ proxy: test ]
    address = [ '127.0.0.0/8' ]
    header  = 'X-Forwarded-For'
    secure  = on"
export JUNO_TEST_A_WS="$A_WS" JUNO_TEST_B_WS="$B_WS"
if have_tls; then
    listen a "wssslport = [ $A_WSS ]"
    export JUNO_TEST_A_WSS="$A_WSS"
fi
