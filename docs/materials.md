## 接领服务台的资料
JSON 文件为 UTF-8。每张表有 `id`，该编号在所属集合中唯一。空字符串表示没有值或不适用。零是明确观测值。除另有说明，数字时间以资料所用当地营业日的零点起算，单位为分钟。带发生与接收时间的记录保留两者，单独给出一项的记录无需再推定另一项。时间窗口含起点、不含到期点，日期另有日期规则。

### `adults.json`
登记确认过的成年身份。人员编号由登记处核发。
字段为 `id`、`role`、`status`。

### `pupils.json`
学员的签到行程和服务台安排。choice 是原先选用的服务台。
字段为 `id`、`group`、`choice`、`day`。

### `relationships.json`
学校认可的角色及其有效区间，时间统一用当地分钟数。
字段为 `id`、`pupil`、`adult`、`kind`、`from_time`、`until_time`。
所用外部记录引用为 `pupil` 对应 `pupils.id`、`adult` 对应 `adults.id`。

### `requests.json`
已由账户方识别人所提供的指定请求，是否形成有效许可由服务确定。
字段为 `id`、`pupil`、`guardian`、`adult`、`venue`、`created_at`、`limit_at`。
所用外部记录引用为 `pupil` 对应 `pupils.id`、`guardian` 对应 `adults.id`、`adult` 对应 `adults.id`。

### `observations.json`
依来源和编号唯一。transfer_started 的地点为转出方，transfer_received 为接收方。limited_pending 暂未明确其对象边界，limited_confirmed 确定对该人有效的限制。received_at 供按到达时间复用。
字段为 `id`、`source`、`observed_at`、`received_at`、`kind`、`pupil`、`adult`、`venue`、`related`。
所用外部记录引用为 `pupil` 对应 `pupils.id`、`adult` 对应 `adults.id`。

### 服务写入的记录
服务自己生成的记录沿用同一形状：核验 `V-*`、指定 `D-*`、撤回 `W-*`、事实
`X-*`、事件单 `C-*`，审计决定存放在 `state` 输出里。这些记录只有合成编号和
分钟数。

### 时间与来源
登记处可以在本地为指定人返回已核验身份。柜台和带队记录有各自独立的来源。移交只有实际接到的记录才改变实际保管方。scope 通知处于待核时，pupil 字段是登记处此时已知的一个对象，不代表完整边界。

判断既往事实（例如一笔交回是否合规）时按 `observed_at` 看当时已生效的事实；
判断此刻能不能放人时按服务台已经收到的记录看。因此晚到的回执既不推翻已经
发生的交回，也不让柜台在范围未核清时提前放人。
