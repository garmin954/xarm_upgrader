"""xArm SDK adapter boundary.

Phase 1 deliberately contains no SDK calls: SDK return shapes must be captured
from a real DG1000 + XS1305 before mapping code is written. Each device will
get its own ``XArmAPI(ip)`` instance, explicitly connected, with no module-level
singleton.
"""
