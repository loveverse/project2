"""数据提供者包。

导入时安装 ``py_mini_racer`` 进程级串行锁，避免多线程并发创建 V8 实例导致
整个后端进程被 FATAL 崩溃。
"""

from qd.providers.js_guard import install as _install_js_guard

_install_js_guard()
