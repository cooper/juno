# batch.
from lib.harness import *

@test
def batch_not_sent_without_cap():
    # covered indirectly: no BATCH lines to non-batch clients during labeled WHOIS
    a = client('bn', A, caps=['labeled-response', 'message-tags'])
    a.send(f'@label=z WHOIS {a.nick}')
    la = a.read(1)
    assert not find(la, lambda l: cmd_of(l) == 'BATCH'), la
