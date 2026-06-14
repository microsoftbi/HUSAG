// ============================================================
// SQLRAG 知识图谱 - Schema 描述（喂给 LLM）
// ============================================================

// 节点标签 (Label) 与属性 (properties)：

(:Person {name, role, affiliation, status, notes})
  // 人物。status 取值：存活/死亡/在逃/被捕/已结案

(:CaseNode {name, case_type, status, time_range, notes})
  // 案件。case_type：命案/抢劫/贪腐/洗钱/文物走私 等

(:Organization {name, org_type, notes})
  // 组织/机构。org_type：公安机关/企业/政府/媒体/犯罪团伙

(:Location {name, location_type, city, notes})
  // 地点。location_type：城市/建筑/野外/交通枢纽

(:Item {name, item_type, is_evidence, notes})
  // 物品/证据。item_type：证据/赃物/凶器/财物/信件

(:Event {name, event_type, notes})
  // 事件。event_type：犯罪/追捕/交易/死亡/抓捕

// ============================================================
// 关系类型 (按 from -> to 方向)：
// ============================================================

(:Person)-[:WORKS_AT {position}]->(:Organization)
(:Person)-[:SUBORDINATE_OF {description}]->(:Person)
(:Person)-[:INVESTIGATES {role}]->(:CaseNode)              // role：主办/协办/参与
(:Person)-[:SUSPECT_OF {degree, notes}]->(:CaseNode)        // degree：重大嫌疑/一般嫌疑/已排除
(:Person)-[:PERPETRATOR_OF {confession}]->(:CaseNode)       // confession：是否认罪 0/1
(:Person)-[:VICTIM_OF {cause}]->(:CaseNode)                 // cause：死因/伤因
(:Person)-[:LOCATED_IN {description}]->(:Location)
(:Person)-[:OWNS {description}]->(:Item)
(:Person)-[:FOUND {scene, notes}]->(:Item)
(:Item)-[:TRANSFERRED_TO {method, notes}]->(:Person)        // method：交易/抢劫/赠予/销赃
(:Person)-[:WITNESS {notes}]->(:Event)
(:Person)-[:RELATED_TO {relationship}]->(:Person|:Organization)  // relationship：兄弟/情侣/夫妻/亲戚 等
(:Person)-[:CONFLICT_WITH {reason}]->(:Person)
(:Person)-[:COOPERATES_WITH {notes}]->(:Person)
(:CaseNode)-[:REPORTED_BY {notes}]->(:Person)
(:CaseNode)-[:CONNECTED_TO {relation}]->(:CaseNode)         // relation：因果/同一证据/同一嫌疑人
(:Event)-[:OCCURS_AT {time}]->(:Location)
(:Item)-[:EVIDENCE_OF {relevance}]->(:CaseNode)
(:Person)-[:COVERS_UP {method}]->(:CaseNode)
(:Person)-[:COMMUNICATES_WITH {direction, notes}]->(:Person)  // direction：拨出/接听/未接

// ============================================================
// 重点提示：
// - 所有节点用 name 作为业务唯一键
// - 关系类型已在数据库中存在；不要用未列出的关系类型
// - 涉及的人物名、案件名都是中文，匹配时用单引号 ' 包裹
// - 大小写敏感
