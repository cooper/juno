# The health and metrics endpoint. Only a.test has one (test/conf/health.sh).
from lib.harness import *
from lib.common import *

import json

HEALTH = int(os.environ.get('JUNO_TEST_A_HEALTH') or 0)

# (status, headers, body) for an HTTP request to a.test's health endpoint
def health_http(path='/health', method='GET'):
    if not HEALTH:
        raise Skip('JUNO_TEST_A_HEALTH is not set')
    s = socket.create_connection(('127.0.0.1', HEALTH))
    s.settimeout(3)
    s.sendall(f'{method} {path} HTTP/1.0\r\nHost: localhost\r\n\r\n'.encode())
    data = b''
    while True:
        d = s.recv(65536)
        if not d:
            break
        data += d
    s.close()
    head, _, body = data.partition(b'\r\n\r\n')
    lines = head.decode().split('\r\n')
    headers = dict(l.split(': ', 1) for l in lines[1:])
    # a HEAD response has the length of what GET would send
    assert method == 'HEAD' or int(headers['Content-Length']) == len(body), \
        f'Content-Length {headers["Content-Length"]}, body {len(body)}'
    return int(lines[0].split()[1]), headers, body.decode()

def health():
    status, headers, body = health_http()
    assert headers['Content-Type'] == 'application/json', headers
    h = json.loads(body)
    assert status == (200 if h['status'] == 'ok' else 503), f'{status} {h}'
    return h

# what LUSERS says: (global users, servers, channels, local users, linked)
def lusers(c):
    mark = len(c.log)
    c.send('LUSERS')
    c.wait(' 255 ')
    c.read(0.3)
    by = {cmd_of(l): l for l in c.log[mark:]}
    n = lambda l: [int(x) for x in re.findall(r'\d+',
                                              ' '.join(params_of(l)[1:]))]
    g_vis, g_inv, servers = n(by['251'])
    l_users, linked = n(by['255'])
    return (g_vis + g_inv, servers, int(params_of(by['254'])[1]),
            l_users, linked)

def health_counts(h):
    return (h['users']['global'], h['servers']['total'], h['channels'],
            h['users']['local'], h['servers']['linked'])

@test
def health_counts_match_lusers():
    c = client('hc')
    chan = '#' + nick('hchan')
    join(chan, c)

    # clients from earlier tests may still be leaving, so ask until LUSERS
    # and the endpoint agree
    for _ in range(10):
        before, h = lusers(c), health()
        if health_counts(h) == before == lusers(c):
            break
        time.sleep(0.5)
    assert health_counts(h) == before, f'{health_counts(h)} != {before}'
    assert h['server'] == 'a.test' and h['status'] == 'ok', h
    assert h['servers']['linked'] >= 1 and h['links']['b.test']['connected'], h
    assert h['connections'] >= h['users']['local'] + 1, h
    assert h['uptime'] >= h['since_reload'] >= 0, h
    assert h['messages']['total'] > 0 and h['messages']['per_second'] > 0, h
    assert h['sendq']['total'] >= h['sendq']['max'] >= 0, h
    assert h['memory'] is None or h['memory'] > 1 << 20, h
    assert all(type(v) is int for v in health_counts(h)), h

    # nothing that identifies a user
    body = health_http()[2]
    assert c.nick not in body and chan not in body, body

    # one more channel is counted
    c.send('JOIN ' + chan + 'x')
    drain(c)
    assert health()['channels'] == h['channels'] + 1

@test
def health_shows_a_link_going_down():
    h = health()
    assert h['links']['fake.test'] == {
        'connected': False, 'autoconnect': False, 'sendq': 0}, h['links']
    servers = h['servers']['total']
    f = Fake()
    try:
        assert f.ready, f'fake.test did not link: {f.log[-5:]}'
        h = health()
        assert h['links']['fake.test']['connected'], h['links']
        assert h['servers']['total'] == servers + 1, h['servers']
    finally:
        f.close()
    end = time.time() + 5
    while time.time() < end and health()['links']['fake.test']['connected']:
        time.sleep(0.3)
    h = health()
    assert not h['links']['fake.test']['connected'], h['links']
    assert h['servers']['total'] == servers, h['servers']

@test
def health_metrics_and_other_requests():
    status, headers, body = health_http('/metrics')
    assert status == 200 and headers['Content-Type'].startswith('text/plain')
    m = dict(l.rsplit(' ', 1) for l in body.splitlines()
             if not l.startswith('#'))
    h = health()
    assert m['juno_up'] == '1' and m['juno_healthy'] == '1', body
    assert int(m['juno_channels']) == h['channels'], body
    assert m['juno_link_up{link="b.test"}'] == '1', body
    assert m['juno_link_up{link="fake.test"}'] == '0', body
    assert int(m['juno_messages_received_total']) > 0, body

    status, headers, body = health_http('/health', 'HEAD')
    assert status == 200 and body == '', (status, body)
    assert int(headers['Content-Length']) > 0, headers
    assert health_http('/nope')[0] == 404
    assert health_http('/health', 'POST')[0] == 405

@test
def health_endpoint_survives_rehash():
    # a rehash reconfigures ircd's listeners; this one must not become one
    o = oper('hr')
    o.send('REHASH')
    wait_for(o, lambda l: 'rehash' in l.lower())
    assert health()['status'] == 'ok'
