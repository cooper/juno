# JELP relaying (cases/jelp_relay.py). relay1.test and relay2.test are fake
# JELP servers that link to a.test and b.test, to check what those relay
# between them. Every server has connect blocks for the two, which allow
# account data over plaintext. The link between a.test and b.test allows it
# too: neither runs Account, so they only pass account data on.
conf all "[ connect: relay1.test ]
    address          = [ '127.0.0.1' ]
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
    unsafe_plaintext_accounts = on
[ connect: relay2.test ]
    address          = [ '127.0.0.1' ]
    send_password    = 'test'
    receive_password = 'test'
    encryption       = 'none'
    unsafe_plaintext_accounts = on"
link a 'unsafe_plaintext_accounts = on'
link b 'unsafe_plaintext_accounts = on'
