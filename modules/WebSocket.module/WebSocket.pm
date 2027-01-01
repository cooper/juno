# Copyright (c) 2026, Mitchell Cooper
#
# @name:            "WebSocket"
# @package:         "M::WebSocket"
# @description:     "IRCv3 WebSocket transport for client connections"
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::WebSocket;

# Client connections on wsport and wssslport listeners speak WebSocket
# (RFC 6455) instead of raw IRC. Each WebSocket message is one IRC line with no
# CRLF, as in https://ircv3.net/specs/extensions/websocket
#
# This adds the ws transport to %connection::transports, which the listeners
# and the connections' reading and sending go through.
#
# The connection keeps its state in $conn->{websocket}:
#
#   buffer      bytes received which haven't been handled yet
#   open        true once the opening handshake has been answered
#   protocol    the subprotocol agreed on, if any
#   text        true if lines are sent as text messages, false for binary
#   message     the message being received in fragments: [ opcode, data ]
#   pending     lines sent before the handshake was answered
#   closed      true once a close frame has been sent; nothing is sent after
#

use warnings;
use strict;
use 5.010;

use Digest::SHA  qw(sha1);
use MIME::Base64 qw(encode_base64);
use Encode       ();
use Socket       qw(AF_INET AF_INET6 inet_pton inet_ntop);
use utils qw(conf irc_match ref_to_list);

our ($api, $mod, $me, $pool, $conf);

# RFC 6455 section 1.3
my $GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

# the most the opening handshake may be
my $MAX_HANDSHAKE = 8192;

# opcodes
my ($OP_CONT, $OP_TEXT, $OP_BINARY, $OP_CLOSE, $OP_PING, $OP_PONG) =
   (0x0,      0x1,      0x2,        0x8,       0x9,      0xA);

# the subprotocols. both are always offered; the client's order is respected.
my %subprotocols = ('binary.ircv3.net' => 0, 'text.ircv3.net' => 1);

sub init {
    $connection::transports{ws} = {
        start           => \&start,
        receive         => \&receive,
        send_line       => \&send_line,
        close           => sub { send_close(shift, 1000) },
        line_shorter_by => 2    # no CRLF
    };

    # a reloaded module starts with this set, and it stays set. void needs to
    # know whether this module is being reloaded at the time.
    delete $mod->{reloading};

    return 1;
}

# when it's reloaded, connections carry on with their state as it is.
# otherwise nothing can read their frames anymore, so they're closed.
sub void {
    if (!$mod->{reloading}) {
        $_->done('WebSocket support unloaded') for grep {
            ($_->{transport} // '') eq 'ws'
        } $pool->connections;
    }
    delete $connection::transports{ws};
    return 1;
}

# a new connection on a WebSocket listener. it starts with the handshake.
sub start {
    my $conn = shift;
    $conn->{websocket} = { buffer => '', pending => [] };
}

###############
### READING ###
###############

# handle data received from the connection. returns the IRC lines in it, each
# ending with a newline, or nothing if the connection was closed.
sub receive {
    my ($conn, $data) = @_;
    my $ws = $conn->{websocket};
    $ws->{buffer} .= $data;

    # the opening handshake comes first.
    if (!$ws->{open}) {
        _handshake($conn) or return '';
    }

    # then frames.
    my $lines = '';
    while (!$conn->{goodbye}) {
        my ($fin, $op, $payload) = _next_frame($conn) or last;

        # control frames can come between the fragments of a message.
        if ($op == $OP_CLOSE) {
            send_close($conn, length $payload ? 1000 : undef);
            $conn->done('Connection closed');
            last;
        }
        if ($op == $OP_PING) {
            _write($conn, _frame($OP_PONG, $payload));
            next;
        }
        next if $op == $OP_PONG;

        # the start of a message, or the rest of one.
        my $message = $ws->{message};
        if ($op == $OP_CONT) {
            return _fail($conn, 1002, 'continuation without a message')
                if !$message;
            $message->[1] .= $payload;
        }
        else {
            return _fail($conn, 1002, 'new message before the last ended')
                if $message;
            $message = $ws->{message} = [ $op, $payload ];
        }
        return _fail($conn, 1009, 'message too long')
            if length $message->[1] > _max_message($conn);
        next if !$fin;

        # a whole message. text must be UTF-8.
        delete $ws->{message};
        my ($type, $line) = @$message;
        return _fail($conn, 1007, 'text message is not UTF-8')
            if $type == $OP_TEXT && !_is_utf8($line);

        # it's one line, but any trailing CR or LF isn't part of it.
        $line =~ s/[\r\n]+\z//;
        $lines .= "$line\n";
    }

    return $conn->{goodbye} ? undef : $lines;
}

# the opening handshake. returns true once it has been answered.
sub _handshake {
    my $conn = shift;
    my $ws = $conn->{websocket};

    # wait for the whole request.
    my $end = index $ws->{buffer}, "\r\n\r\n";
    if ($end == -1) {
        return _reject($conn, '431 Request Header Fields Too Large')
            if length $ws->{buffer} > $MAX_HANDSHAKE;
        return;
    }
    return _reject($conn, '431 Request Header Fields Too Large')
        if $end > $MAX_HANDSHAKE;
    my $request = substr $ws->{buffer}, 0, $end + 4, '';

    # the request line and the headers. a header which is repeated is the
    # same as one with all of the values, separated by commas.
    my ($line, @headers) = split /\r\n/, $request;
    my %h;
    foreach (@headers) {
        my ($key, $value) = m/^([^:\s]+):[ \t]*(.*?)[ \t]*$/ or next;
        $key = lc $key;
        $h{$key} = exists $h{$key} ? "$h{$key}, $value" : $value;
    }
    my %tokens = map { lc($_) => 1 }
        map { split /\s*,\s*/ } grep defined, @h{'upgrade', 'connection'};
    my $key = $h{'sec-websocket-key'} // '';

    # is it a WebSocket handshake?
    return _reject($conn, '400 Bad Request')
        if $line !~ m{^GET \S+ HTTP/1\.[1-9]$}
        || !$tokens{websocket} || !$tokens{upgrade}
        || $key !~ m{^[A-Za-z0-9+/]{22}==$};
    return _reject($conn, '426 Upgrade Required', 'Sec-WebSocket-Version: 13')
        if ($h{'sec-websocket-version'} // '') ne '13';

    # browsers say which page opened the connection. only allowed ones can.
    # other clients don't send an Origin.
    my $origin = $h{origin};
    return _reject($conn, '403 Forbidden', undef,
        "WebSocket origin not allowed: $origin")
        if defined $origin && !origin_allowed($origin);

    # behind a trusted proxy, the client's address is in a header.
    _use_proxy($conn, \%h);

    # the first subprotocol the client asks for which is supported. if none
    # is, the connection still opens without one, and lines are sent as text.
    my ($protocol) = grep { exists $subprotocols{$_} }
        split /\s*,\s*/, $h{'sec-websocket-protocol'} // '';
    $ws->{protocol} = $protocol;
    $ws->{text}     = $protocol ? $subprotocols{$protocol} : 1;

    # answer.
    my $accept = encode_base64(sha1($key.$GUID), '');
    _write($conn, join "\r\n",
        'HTTP/1.1 101 Switching Protocols',
        'Upgrade: websocket',
        'Connection: Upgrade',
        "Sec-WebSocket-Accept: $accept",
        ($protocol ? "Sec-WebSocket-Protocol: $protocol" : ()),
        '', ''
    );
    $ws->{open} = 1;
    D('WebSocket from '.$conn->{ip}.
        ($conn->{proxy_ip} ? " via $$conn{proxy_ip} ($$conn{proxy})" : '').
        ' with '.($protocol // 'no subprotocol'));

    # send what was held back.
    send_line($conn, $_) foreach @{ delete $ws->{pending} || [] };

    # now the address is known, the lookups and ban checks can start.
    $pool->start_connection($conn);
    return 1;
}

# true if an Origin is in [ websocket ] origins
sub origin_allowed {
    my $origin = shift;
    return irc_match($origin, ref_to_list(conf('websocket', 'origins')));
}

###############
### PROXIES ###
###############

# a trusted proxy, in a [ proxy ] block, says in a header where the client
# connected from. that address replaces the proxy's. with secure on, the
# connection is also secure if the proxy says the client used https or wss.
sub _use_proxy {
    my ($conn, $h) = @_;
    my $name   = trusted_proxy($conn->{ip}) // return;
    my %proxy  = $conf->hash_of_block(['proxy', $name]);
    my $header = lc($proxy{header} // 'X-Forwarded-For');
    my $value  = $h->{$header};

    # each hop is [ address, scheme ]. the proxy adds the last one, and anything
    # before it could have come from the client. so walk back from the end past
    # other trusted proxies; the first address which isn't one is the client.
    # if the header isn't a list of addresses, as far as it goes back, the
    # proxy's own address is kept.
    my @hops = !defined $value          ? ()
             : $header eq 'forwarded'   ? _forwarded($value)
             : map [ $_ ], split /,/, $value;
    my ($ip, $scheme);
    foreach my $hop (reverse @hops) {
        my $hop_ip = _clean_ip($hop->[0]) // last;
        ($ip, $scheme) = ($hop_ip, $hop->[1]);
        last if !defined trusted_proxy($ip);
    }
    if (!defined $ip) {
        D("Proxy $name ($$conn{ip}) gave no client address in $header");
        return;
    }

    # the scheme is in the same Forwarded element, or the last of
    # X-Forwarded-Proto.
    $scheme //= (split /\s*,\s*/, $h->{'x-forwarded-proto'} // '')[-1]
        if $header ne 'forwarded';
    $conn->{ssl} = 1
        if $proxy{secure} && lc($scheme // '') =~ m/^\s*(https|wss)\s*$/;

    # the address and hostname are the client's now. the class is chosen
    # again by them. Ident has no connection from the client to ask about.
    $conn->{proxy}    = $name;
    $conn->{proxy_ip} = $conn->{ip};
    $conn->{ip}       = $conn->{host} = $ip;
    delete $conn->{class_name};
}

# the name of the [ proxy ] block which trusts an address, if any.
# the first by name wins if more than one does.
sub trusted_proxy {
    my $ip = shift;
    foreach my $name (sort $conf->names_of_block('proxy')) {
        return $name if grep { _address_match($ip, $_) }
            ref_to_list(conf(['proxy', $name], 'address'));
    }
    return;
}

# true if an address matches a mask: an address with wildcards, or a network
# in CIDR notation like 10.0.0.0/8 or fd00::/8
sub _address_match {
    my ($ip, $mask) = @_;
    my ($net, $bits) = $mask =~ m{^(.+)/(\d+)$}
        or return irc_match($ip, $mask);
    my ($ip_bin, $net_bin) = (_pton($ip), _pton($net));
    return if !defined $ip_bin || !defined $net_bin
        || length $ip_bin != length $net_bin
        || $bits > 8 * length $net_bin;
    return unpack("B$bits", $ip_bin) eq unpack("B$bits", $net_bin);
}

# an address in binary, or undef if it isn't one
sub _pton {
    my $ip = shift;
    return inet_pton(index($ip, ':') == -1 ? AF_INET : AF_INET6, $ip);
}

# an address from a header, without quotes, brackets or a port, the way
# connections' addresses are written. undef if it isn't an address, like
# Forwarded's "unknown" or "_hidden".
sub _clean_ip {
    my $ip = shift // return;
    $ip =~ s/^\s+|\s+$//g;
    $ip =~ s/^"(.*)"$/$1/;
    if    ($ip =~ m/^\[([^\]]+)\](?::\d+)?$/) { $ip = $1 }  # [IPv6]:port
    elsif ($ip =~ m/^([\d.]+):\d+$/)          { $ip = $1 }  # IPv4:port
    my $bin = _pton($ip) // return;
    $ip = inet_ntop(length $bin == 4 ? AF_INET : AF_INET6, $bin);
    return utils::safe_ip(utils::embedded_ipv4($ip) || $ip);
}

# the for= and proto= of each element of a Forwarded header (RFC 7239)
sub _forwarded {
    my @hops;
    foreach my $element (split /,/, shift) {
        my %param;
        foreach (split /;/, $element) {
            my ($key, $value) = m/^\s*([^=\s]+)\s*=\s*(.*?)\s*$/ or next;
            $value =~ s/^"(.*)"$/$1/;
            $param{ lc $key } = $value;
        }
        push @hops, [ @param{'for', 'proto'} ];
    }
    return @hops;
}

# refuse the handshake and close the connection
sub _reject {
    my ($conn, $status, $header, $reason) = @_;
    _write($conn, join "\r\n",
        "HTTP/1.1 $status",
        'Connection: close',
        'Content-Length: 0',
        ($header ? $header : ()),
        '', ''
    );
    $conn->done($reason // "WebSocket handshake failed ($status)");
    return;
}

# take the next frame from the buffer, if all of it is there.
# returns (fin, opcode, unmasked payload), or nothing.
sub _next_frame {
    my $conn = shift;
    my $buf = \$conn->{websocket}{buffer};
    return if length $$buf < 2;

    my ($b1, $b2) = unpack 'CC', $$buf;
    my ($fin, $rsv, $op) = ($b1 & 0x80, $b1 & 0x70, $b1 & 0x0F);
    my ($masked, $len)   = ($b2 & 0x80, $b2 & 0x7F);

    # the length might be in the next 2 or 8 bytes.
    my $offset = 2;
    if ($len == 126) {
        return if length $$buf < 4;
        $len = unpack 'n', substr($$buf, 2, 2);
        $offset = 4;
    }
    elsif ($len == 127) {
        return if length $$buf < 10;
        my ($high, $low) = unpack 'NN', substr($$buf, 2, 8);
        $len = $high ? ~0 : $low;   # far too long either way
        $offset = 10;
    }

    # check the frame before waiting for all of it.
    my $control = $op & 0x8;
    return _fail($conn, 1002, 'reserved bits set')     if $rsv;
    return _fail($conn, 1002, 'unmasked frame')        if !$masked;
    return _fail($conn, 1002, "unknown opcode $op")
        if $op > $OP_BINARY && $op < $OP_CLOSE || $op > $OP_PONG;
    return _fail($conn, 1002, 'bad control frame')
        if $control && ($len > 125 || !$fin);
    return _fail($conn, 1009, 'message too long')
        if $len > _max_message($conn);

    # wait for the rest.
    return if length $$buf < $offset + 4 + $len;
    my $mask    = substr $$buf, $offset, 4;
    my $payload = substr $$buf, $offset + 4, $len;
    substr($$buf, 0, $offset + 4 + $len) = '';

    # unmask it.
    $payload ^= substr($mask x (int($len / 4) + 1), 0, $len) if $len;

    return ($fin, $op, $payload);
}

# the most a message can be: the tag data plus the rest of the line.
# the line limit itself is checked like any other line.
sub _max_message {
    my $conn = shift;
    return 4096 + ($conn->class_max('bytes_line') // 2048);
}

# close the connection because the client broke the protocol
sub _fail {
    my ($conn, $code, $reason) = @_;
    send_close($conn, $code);
    $conn->done("WebSocket error: $reason");
    return;
}

# true if a string of bytes is valid UTF-8
sub _is_utf8 {
    my $bytes = shift;
    return eval { Encode::decode('UTF-8', $bytes, Encode::FB_CROAK()); 1 };
}

###############
### SENDING ###
###############

# send an IRC line as a message. lines sent before the handshake is answered
# are held until it is.
sub send_line {
    my ($conn, $line) = @_;
    my $ws = $conn->{websocket};
    return if $ws->{closed};
    if (!$ws->{open}) {
        push @{ $ws->{pending} }, $line;
        return;
    }

    # bytes, as they'd be written to a socket.
    utf8::downgrade($line, 1) or utf8::encode($line);

    # text messages must be UTF-8, so anything that isn't is replaced
    # with U+FFFD.
    if ($ws->{text}) {
        $line = Encode::encode('UTF-8', Encode::decode('UTF-8', $line))
            if !_is_utf8($line);
        return _write($conn, _frame($OP_TEXT, $line));
    }

    _write($conn, _frame($OP_BINARY, $line));
}

# send a close frame, once. nothing is sent after it.
sub send_close {
    my ($conn, $code) = @_;
    my $ws = $conn->{websocket} or return;
    return if !$ws->{open} || $ws->{closed}++;
    _write($conn, _frame($OP_CLOSE, defined $code ? pack('n', $code) : ''));
}

# a frame from the server, which isn't masked
sub _frame {
    my ($op, $payload) = @_;
    my $len  = length $payload;
    my $head = $len < 126   ? pack('CC',   0x80 | $op, $len)
             : $len < 65536 ? pack('CCn',  0x80 | $op, 126, $len)
             :                pack('CCNN', 0x80 | $op, 127, 0, $len);
    return $head.$payload;
}

sub _write {
    my ($conn, $data) = @_;
    my $stream = $conn->stream or return;
    $stream->write_handle or return;
    $stream->write($data);
}

$mod
