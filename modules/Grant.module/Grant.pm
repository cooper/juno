# Copyright (c) 2016, Mitchell Cooper
#
# Created on Mitchells-Mac-mini.local
# Fri Aug  8 15:47:20 EDT 2014
# Grant.pm
#
# @name:            'Grant'
# @package:         'M::Grant'
# @description:     'grant privileges to a user'
#
# @depends.bases+   'UserCommands', 'OperNotices'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Grant;

use warnings;
use strict;
use 5.010;

use utils qw(gnotice simplify broadcast);

our ($api, $mod, $pool, $me);

our %user_commands = (
    GRANT => {
        code    => \&grant,
        desc    => 'grant privileges to a user',
        params  => '-oper(grant) user ...'
    },
    UNGRANT => {
        code    => \&ungrant,
        desc    => "revoke a user's privileges",
        params  => '-oper(grant) user ...'
    }
);

our %oper_notices = (
    grant   => '%s granted flags to %s: %s',
    ungrant => '%s removed flags from %s: %s'
);

sub grant {
    my ($user, $event, $t_user, @flags) = @_;

    # other servers read a '-' prefix as a removal.
    if (grep { substr($_, 0, 1) eq '-' } @flags) {
        $user->server_notice(grant => 'Use UNGRANT to remove flags');
        return;
    }

    # only the flags the user doesn't have already.
    my %has = map { $_ => 1 } $t_user->flags;
    @flags  = grep { !$has{$_} } simplify(@flags);

    # none added.
    if (!@flags) {
        $user->server_notice(grant => 'User already has all of those flags');
        return;
    }

    # remote user. send out FOPER. TS6 can't carry it, so if the user is
    # behind a TS6 link, stop here and announce nothing. (if the TS6 server
    # is further away, the server linked to it drops the FOPER.)
    if (!$t_user->is_local &&
        !$t_user->forward(force_oper => $me, $t_user, @flags)) {
        $user->server_notice(grant =>
            "Can't change the flags of users on $$t_user{server}{name}");
        return;
    }

    # notice
    gnotice($user, grant =>
        $user->notice_info, $t_user->notice_info, "@flags");

    # local user
    if ($t_user->is_local) {

        # add the flags
        @flags = $t_user->add_flags(@flags);
        $t_user->update_flags;

        # tell other servers
        broadcast(oper => $t_user, @flags);
    }

    return 1;
}

sub ungrant {
    my ($user, $event, $t_user, @flags) = @_;

    # removing all flags.
    @flags = $t_user->flags if $flags[0] eq '*';

    # only the flags the user has.
    my %has = map { $_ => 1 } $t_user->flags;
    @flags  = grep { $has{$_} } simplify(@flags);

    # none removed.
    if (!@flags) {
        $user->server_notice(grant => "User doesn't have any of those flags");
        return;
    }

    # remote user. send out FOPER. TS6 can't carry it, so if the user is
    # behind a TS6 link, stop here and announce nothing. (if the TS6 server
    # is further away, the server linked to it drops the FOPER.)
    if (!$t_user->is_local &&
        !$t_user->forward(force_oper => $me, $t_user, map { "-$_" } @flags)) {
        $user->server_notice(grant =>
            "Can't change the flags of users on $$t_user{server}{name}");
        return;
    }

    # notice
    gnotice($user, ungrant =>
        $user->notice_info, $t_user->notice_info, "@flags");

    # local user
    if ($t_user->is_local) {

        # remove the flags
        @flags = $t_user->remove_flags(@flags);
        $t_user->update_flags;

        # tell other servers
        broadcast(oper => $t_user, map { "-$_" } @flags);
    }

    return 1;
}

$mod
