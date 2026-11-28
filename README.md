# 接领服务台

在本地合成资料上实际办理秋假研学小组的接领。编号、地址和身份均为演练专用；
本服务不接收、也不保存真实证件或生物特征。

## 角色与可办理的事

| 角色 | 谁 | 能做什么 |
| --- | --- | --- |
| 登记处 `registrar` | 学校登记处 | 返回已核验身份；登记监护人指定；撤回指定；发布限制与范围通知 |
| 柜台 `desk` | 东馆 `east` / 西馆 `west` 值班人员 | 核对本柜台保管责任；核验接领人；办理交回；发起与接收跨馆移交；确认改由原柜台保管 |
| 接领人 `guardian` / `delegate` / `contact` | 监护人、受指定人、报名联系人 | 查询自己有权获知的接领状态与下一步 |
| 带队记录 `guide` | 可信带队记录 | 报告现场已完成的交回 |
| 服务主管 `supervisor` | 服务主管 | 责任追溯；核清冻结范围；提交晚到的可信交回事实；核对晚到回执 |
| 柜台 `desk`（同上） | 东馆 / 西馆值班人员 | 也可按实际发生时间提交本柜台的晚到交回事实 |

## 关键规则

- **不能凭回执或姓名找孩子。** 学员只按 `pupils.id` 办理，报名回执编号或成年人
  姓名都不是查询键。
- **指定范围窄。** 监护人须本人核验后由登记处登记；许可只作用于该学员、当天
  行程和该场馆的一次接领。报名联系人（`contact`）只有通知权限。
- **身份与保管方同时核对。** 交回前须有接领人本人核验，且当前实际保管方就是
  本柜台。跨馆移交进行中时，两个柜台都不能向成年人交回，直到一端确认实际
  接到，或双方明确改由原柜台继续保管。
- **限制优先。** 面向受限成年人或受限学员的指定与交接一律拒绝，即使指定早已
  登记。登记处可以先发临时冻结：范围未核清时，同组学员暂停对外交回，已被
  明确排除的学员仍可办理。
- **事实按发生时间生效。** 晚到的回执不能推翻已经发生的交回；也不能在去向
  未知时让另一个窗口抢先放人。
- **交回只发生一次。** 同一个学员不会被第二个人、第二次移交或新的联系人再次
  交回。撤回指定只有在实际交回之前才起作用。
- **事后提交。** 若窗口在限制生效后已经完成交回，由柜台或服务主管按实际发生
  时间提交该事实：事实保留、学员不会被重新记为待接领；若核对发现身份、接领
  权或保管方对不上，另开事件单转服务主管，这笔交回也不算合规。

## 运行

```sh
python3 materials.py                 # 资料工具
python3 -m pickup_service --help     # 服务台 CLI
python3 -m unittest discover -s tests
```

演练默认按本机时间换算成当天分钟数；要复现资料里的时刻，用 `--now`。
`--state` 把演练进度存成一个 JSON 文件，只含合成编号和分钟数。

### 示例：东馆收到孩子，转到西馆，再由监护人指定的成年人接走

```sh
S="--state /tmp/pickup.json"
python3 -m pickup_service $S --now 530 verify  --actor REG       --role registrar A-2
python3 -m pickup_service $S --now 535 status  --actor east-desk --role desk --venue east L-31
python3 -m pickup_service $S --now 536 release --actor east-desk --role desk --venue east L-31 A-2 --request P-21
#   -> refused: transfer_in_progress（移交进行中，两端都不能放人）
python3 -m pickup_service $S --now 539 receive-transfer --actor west-desk --role desk --venue west L-31 east
python3 -m pickup_service $S --now 540 release --actor west-desk --role desk --venue west L-31 A-2 --request P-21
python3 -m pickup_service $S --now 541 trace   --actor A-5       --role supervisor L-31
```

### 常用查询

```sh
# 值班人员核对：这名成年人此刻能不能接、如果走错了去哪
python3 -m pickup_service --now 540 check-pickup --actor west-desk --role desk --venue west L-31 A-2

# 接领人自己查（只能查到自己有权知道的范围）
python3 -m pickup_service --now 540 my-pickup --actor A-2 --role delegate L-31 --at-venue west

# 服务主管看身份证明、接领决定、现场事实各自起了什么作用
python3 -m pickup_service --now 600 trace --actor A-5 --role supervisor L-31

# 主管核清冻结范围（之后由登记处登记确认或排除）
python3 -m pickup_service --now 565 resolve-scope --actor A-5 --role supervisor L-32 --pending E-13 --affected no
```

## 判定口径

- `observed_at` 是事实实际发生、生效的时间；`received_at` 是服务台收到记录
  的时间。判断一次既往交回是否合规，看当时已生效的身份、限制和保管方；判断
  此刻能否放人，看服务台已经收到的记录。
- 指定有效须同时满足：由该学员的监护人本人核验后登记；作用于该学员、该场馆；
  在有效时间内；未被撤回；不与已确认的限制冲突；接领人身份已核验且未停用。
- 已确认的限制按对象区分：限定某人、限定某个学员，或限定某人与某学员的组合；
  面向受限对象的指定与交接一律拒绝。
- `limited_pending` 只用于范围未核清的冻结：同组学员暂停对外交回，主管核清并
  由登记处登记 `outside_pending_scope` 后，未受影响的同组学员可继续办理。
  对象边界未写明的冻结不假定任何学员不受影响。
- `transfer_received` 只有实际接到的记录才改变保管方；`transfer_returned` 表示
  双方明确改由原柜台继续保管。两者都清除进行中的移交。

## 代码结构

- `pickup_service/materials.py`：读取并校验合成资料。
- `pickup_service/engine.py`：按发生时间重放事实，算保管方、限制、指定与交回
  是否合规。
- `pickup_service/service.py`：各角色的办理入口和审计记录。
- `pickup_service/store.py`：会话与演练状态（只存编号与分钟数）。
- `pickup_service/cli.py`：命令行。
- `tests/test_service.py`：角色、限制、移交、晚到事实与追溯的场景测试。

字段定义见 [资料说明](docs/materials.md)。
