# Copyright (c) 2026, Mitchell Cooper
#
# JELP.pm
#
# @name:            'ReadMarker::JELP'
# @package:         'M::ReadMarker::JELP'
# @description:     'JELP read marker propagation'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# depends on JELP::Base, but don't put that here.
# companion submodule loading takes care of it.
#
package M::ReadMarker::JELP;

use warnings;
use strict;
use 5.010;

use utils qw(irc_lc);

our ($api, $mod, $pool, $me);

our %jelp_incoming_commands = (
    MARKREAD => {
                  # :sid MARKREAD   serv_mask act_name target time
        params => '-source(server)  *         *        *      *',
        code   => \&in_markread
    }
);

our %jelp_outgoing_commands = (
    read_marker => \&out_markread
);

# MARKREAD: an account's read marker for a target.
#
#   serv_mask   '*' for every server, or the one server it's for
#   act_name    the account
#   target      channel or nick, or '*' with time '*' to forget the account
#   time        YYYY-MM-DDThh:mm:ss.sssZ
#
sub in_markread {
    my ($server, $msg, $source_serv, $serv_mask, $act_name, $target, $time) = @_;

    # for every server.
    if ($serv_mask eq '*') {
        M::ReadMarker::remote_marker($act_name, $target, $time);
        $msg->broadcast(read_marker => @_[2..6]);
        return 1;
    }

    # for us.
    if (irc_lc($serv_mask) eq irc_lc($me->name)) {
        M::ReadMarker::remote_marker($act_name, $target, $time);
        return 1;
    }

    #=== Forward ===#
    $msg->forward_to_mask($serv_mask, read_marker => @_[2..6]);
    return 1;
}

sub out_markread {
    my ($to_server, $source_serv, $serv_mask, $act_name, $target, $time) = @_;
    ":$$source_serv{sid} MARKREAD $serv_mask $act_name $target $time"
}

$mod
