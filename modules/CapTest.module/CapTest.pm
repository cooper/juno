# Copyright (c) 2026, Mitchell Cooper
#
# @name:            "CapTest"
# @package:         "M::CapTest"
# @description:     "registers dummy capabilities for testing"
#
# @depends.bases+   'Capabilities'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::CapTest;

use warnings;
use strict;
use 5.010;

our ($api, $mod, $pool);

# enough caps that CAP LS and CAP LIST have to be split across lines.
# every tenth has a value.
sub init {
    for my $n (1..40) {
        my $name = sprintf 'juno.test/dummy-%02d', $n;
        $mod->register_capability($name,
            $n % 10 ? () : (value => "value$n")
        ) or return;
    }
    return 1;
}

$mod
