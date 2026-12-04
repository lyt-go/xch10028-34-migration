"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, sample_package_migration

# 迁移路由含固定前缀，必须排在通用 /api/{module} 资源路由之前注册。
ROUTERS = [sample_package_migration, resource]
