"""每日记录的四态状态机：取值、默认进度、展示色系的唯一来源。

状态共有四种：未完成 / 进行中 / 受阻 / 完成。曾经在「进行中」和「完成」之间
加过「待复核」，实际使用中与「进行中」难以区分（都还在自己手上、都要继续推），
反而多一次选择、多一列看板，现已取消：历史数据在迁移里并入「进行中」，
进度保留原值，不丢已填的比例。

取值顺序、默认进度、色系三件事必须只有一个真源，
否则服务端校验、表单胶囊、列表着色、统计口径会各写一套：

- STATUS_CHOICES   同时决定筛选下拉与表单胶囊的排列顺序；
- DEFAULT_PROGRESS 状态↔进度的映射，views 校验、表单联动、批量操作共用；
- TONE             只映射到 tokens.css 已有的语义令牌，不引入新色板。

口径约定：统计里的「未完成」仍指字面状态，不把进行中并进来——
合并会改动首页与看板现成的数字，属于另一次口径变更，不在本次范围。
"""

STATUS_TODO = '未完成'
STATUS_DOING = '进行中'
STATUS_BLOCKED = '受阻'
STATUS_DONE = '完成'

# 顺序即表单胶囊、筛选下拉与看板列的展示顺序：按工作推进的先后排，完成放最后。
STATUS_CHOICES = (
    (STATUS_TODO, '未完成'),
    (STATUS_DOING, '进行中'),
    (STATUS_BLOCKED, '受阻'),
    (STATUS_DONE, '完成'),
)

STATUS_VALUES = tuple(value for value, _ in STATUS_CHOICES)

# 选状态时自动带出的进度：受阻=只做了一小部分，其余由状态唯一确定。
DEFAULT_PROGRESS = {
    STATUS_TODO: 0,
    STATUS_DOING: 50,
    STATUS_BLOCKED: 20,
    STATUS_DONE: 100,
}

# 类名后缀，对应 daily-record.css 的 .dr-status--todo / --doing / --blocked / --done
TONE = {
    STATUS_TODO: 'todo',
    STATUS_DOING: 'doing',
    STATUS_BLOCKED: 'blocked',
    STATUS_DONE: 'done',
}


def tone(status):
    """状态 → 样式后缀；未知状态按「未完成」着色，不留空类名。"""
    return TONE.get(status, 'todo')


def default_progress(status):
    """状态 → 默认进度；未知状态不猜，返回 None 交由调用方保留原值。"""
    return DEFAULT_PROGRESS.get(status)
