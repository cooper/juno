# Copyright (c) 2026, Mitchell Cooper
#
# @name:            'Redact::JELP'
# @package:         'M::Redact::JELP'
# @description:     'JELP message redaction'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# depends on JELP::Base, but don't put that here.
# companion submodule loading takes care of it.
#
package M::Redact::JELP;

use warnings;
use strict;
use 5.010;

our ($api, $mod, $pool, $me);

our %jelp_incoming_commands = (
    REDACT => {
                  # :uid REDACT   target msgid :reason
        params => '-source(user)  *      *     :(opt)',
        code   => \&in_redact
    }
);

our %jelp_outgoing_commands = (
    redact => \&out_redact
);

# a redaction which the source's server has already allowed.
# the target is a channel name or a UID.
sub in_redact {
    my ($server, $msg, $user, $t_name, $msgid, $reason) = @_;
    my $target =
        $pool->lookup_channel($t_name) ||
        $pool->lookup_user($t_name)
        or return;
    M::Redact::do_redact($user, $target, $msgid, $reason);

    # === Forward ===
    $msg->broadcast(redact => $user, $target, $msgid, $reason);

    return 1;
}

sub out_redact {
    my ($to_server, $user, $target, $msgid, $reason) = @_;
    return message->new(
        source   => $user->id,
        command  => 'REDACT',
        params   => [
            $target->isa('channel') ? $target->name : $target->id,
            $msgid,
            length $reason ? $reason : ()
        ],
        sentinel => length $reason
    )->data;
}

$mod
