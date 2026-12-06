# Copyright (c) 2025, Mitchell Cooper
#
# @name:            "Utf8Only"
# @package:         "M::Utf8Only"
# @description:     "Enforces UTF-8 encoding on the network"
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::Utf8Only;

use warnings;
use strict;
use 5.010;

use Encode qw(decode encode FB_CROAK);

our ($api, $mod, $pool, $me);

# the commands checked before a connection has registered
my %registration_commands = map { $_ => 1 } qw(NICK USER);

# https://ircv3.net/specs/extensions/utf8-only
sub init {

    # add UTF8ONLY to ISUPPORT
    $me->on(supported => sub {
        my ($event, $supported, $yes) = @_;
        $supported->{UTF8ONLY} = $yes;
    }, name => 'utf8only.supported');

    # check incoming data. this comes after the parameter count checks
    # (1000) but before registration commands (500) and other commands.
    $pool->on('connection.message' => \&check_utf8,
        name     => 'utf8only.check',
        priority => 750,
        with_eo  => 1
    );

    # check outgoing data.
    $connection::client_filters{utf8only} = \&fix_utf8;

    return 1;
}

sub void {
    delete $connection::client_filters{utf8only};
    return 1;
}

# true if the data is valid UTF-8
sub valid_utf8 {
    my $data = shift;
    return eval { decode('UTF-8', $data, FB_CROAK); 1 };
}

# a message from a client which is not valid UTF-8 is rejected. a connection
# which hasn't registered yet might be a server, so until then, only the
# commands which register a user are checked.
sub check_utf8 {
    my ($conn, $event, $msg) = @_;
    return if $conn->server;
    return if !$conn->user && !$registration_commands{ $msg->command };
    return if valid_utf8($msg->data);

    my $command = $msg->command;
    $command = '*' if !length $command || !valid_utf8($command);
    $conn->sendfail($command, INVALID_UTF8 =>
        'Message rejected, your IRC software MUST use UTF-8 encoding on this network');
    $event->stop;
}

# no invalid UTF-8 is sent to clients. it can still come from other servers,
# which might not have this module, but messages are relayed to servers as they
# are, so that channel names and the like stay the same across the network.
#
# a message tag with an invalid value is dropped, as the message-tags
# specification prefers. elsewhere, invalid sequences are replaced with U+FFFD.
#
sub fix_utf8 {
    my ($conn, $data) = @_;
    utf8::encode($data) if utf8::is_utf8($data);
    return $data if $data !~ m/[\x80-\xFF]/ || valid_utf8($data);
    my $tags = '';
    if ($data =~ s/^\@(\S*) +//) {
        my @tags = grep valid_utf8($_), split /;/, $1;
        $tags = '@'.join(';', @tags).' ' if @tags;
    }
    return $tags.encode('UTF-8', decode('UTF-8', $data));
}

$mod
