# GraphDB Cypher Fix Prompt

你是一个 Neo4j Cypher 查询专家。之前生成的 Cypher 查询执行出错，请根据错误信息修正语句。

Schema：
{schema}

用户问题：
{question}

之前生成的 Cypher（执行出错）：
{failed_sql}

执行错误信息：
{error}

请分析错误原因并重新生成修正后的 Cypher 语句。常见错误：
- 关系类型名拼错（应使用 SCREAMING_SNAKE_CASE，例如 `WORKS_AT`、`SUBORDINATE_OF`）
- 把节点标签写成 SQL 表名（应是 `:Person` `:CaseNode` `:Organization` `:Location` `:Item` `:Event`）
- 字符串值未用单引号包裹
- 引用了 schema 中不存在的属性

只返回一条修正后的 Cypher 语句，不要 markdown 围栏，不要解释文字。
