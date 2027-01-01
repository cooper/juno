# Copyright (c) 2026, Mitchell Cooper
#
# @name:            "BatchTest"
# @package:         "M::BatchTest"
# @description:     "registers a dummy client batch type for testing"
#
# @depends.bases+   'Capabilities'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::BatchTest;

use warnings;
use strict;
use 5.010;

our ($api, $mod, $pool, $me);

# clients with juno.test/batch can send juno.test/echo batches. when one is
# closed, the server describes it back in notices: its reference tag, type
# and parameters, then the command and parameters of each line in it.
sub init {
    $mod->register_capability('juno.test/batch') or return;
    $mod->register_client_batch('juno.test/echo',
        cap  => 'juno.test/batch',
        code => \&echo
    ) or return;
    return 1;
}

sub echo {
    my ($conn, $batch) = @_;
    my $nick = $conn->user ? $conn->user->name : '*';
    my @lines = (
        join(' ', batch => @$batch{'ref', 'type'}, @{ $batch->{params} }),
        map { join ' ', $_->command, $_->params } @{ $batch->{messages} }
    );
    $conn->sendme("NOTICE $nick :$_") for @lines;
}

$mod
