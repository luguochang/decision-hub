"""新订单测试共享只读模板；每个用例在自己的SQLite副本运行。"""

from .test_order_support import order_environment as order_environment
from .test_order_support import order_template as order_template
