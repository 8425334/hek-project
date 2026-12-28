# core-host-engineering-skill

删除项目级与全局目录中的 `engineering` Skill 副本，改由 HEK Core 资产统一托管并经 HEK MCP Server（资源树 + `hek_skill_read` 工具）读取；旧副本按摘要校验事务化清理，`openspec-*` 原生 Skill 注册保持不变。
