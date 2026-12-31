# standard-replies.
from lib.harness import *

@test
def standard_replies_fallback_without_cap():
    a = client('sr', A, caps=[])
    a.send('SETNAME :' + 'y' * 600)
    la = a.read(1)
    assert not find(la, lambda l: cmd_of(l) in ('FAIL', 'WARN', 'NOTE')), f'FAIL sent to non-cap client: {la}'
