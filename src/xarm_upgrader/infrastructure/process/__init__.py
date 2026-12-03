"""Local process execution adapters.

Controller-side scripts are invoked today through SSH. A dedicated local
process runner will be added only if a local operation genuinely needs one;
all calls must specify a timeout and capture sanitised output.
"""
