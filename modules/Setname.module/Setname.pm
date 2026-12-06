# Copyright (c) 2025, Mitchell Cooper
#
# @name:            'Setname'
# @package:         'M::Setname'
# @description:     'IRCv3 setname extension'
#
# @depends.bases+   'UserCommands', 'Capabilities'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Setname;

use warnings;
use strict;
use 5.010;

use utils qw(conf);

our ($api, $mod, $pool, $me);

sub init {

    # register SETNAME user command.
    $mod->register_user_command_new(
        name        => 'SETNAME',
        code        => \&setname,
        description => 'change realname (gecos)',
        parameters  => ':'
    ) or return;

    # register capability.
    $mod->register_capability('setname') or return;

    return 1;
}

# https://ircv3.net/specs/extensions/setname
sub setname {
    my ($user, $event, $new_real) = @_;

    # the realname must not be empty or exceed the limit. a client without the
    # capability is not told; the command is silent for historical reasons.
    my $max = conf('limit', 'realname');
    if (!length $new_real || defined $max && length $new_real > $max) {
        $user->sendstd_cap(setname =>
            FAIL => SETNAME => INVALID_REALNAME => 'Realname is not valid');
        return;
    }

    # the realname has not changed, but confirm it anyway.
    if ($new_real eq $user->{real}) {
        user::sendfrom_to_many_with_opts(
            $user, "SETNAME :$new_real", { cap => 'setname' }, $user
        );
        return 1;
    }

    return $user->do_setname($new_real);
}

$mod
