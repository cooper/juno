# The health and metrics endpoint (cases/health.py), on a.test only.
ports A_HEALTH
modules a Health
conf a "[ health ]
    port = $A_HEALTH"
export JUNO_TEST_A_HEALTH="$A_HEALTH"
