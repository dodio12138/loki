"""让 V0.6 的四个原始测试文件（逐字节未改）跑在仓库内的内核上，而不是参考包上。"""

import sys

from loki.narrative.core import group_core, narrative_core, semantics

for _name, _mod in (("narrative_core", narrative_core), ("group_core", group_core), ("semantics", semantics)):
    sys.modules.setdefault(_name, _mod)
