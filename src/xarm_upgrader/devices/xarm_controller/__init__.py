"""xArm 控制器设备适配器（当前覆盖 Lite6/DG1000）。

具体实现按职责分模块：``session``（生命周期/锁/重启）、``identity``（身份）、
``architecture``（架构门禁）、``version_reader``（版本策略）、
``verification_output``（CO0 复检输出）。调用方直接导入对应子模块，本包
不再做兼容性 re-export。
"""
