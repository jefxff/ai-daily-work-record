import os
import uuid
from datetime import datetime, time, timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .daily_status import STATUS_CHOICES as DAILY_STATUS_CHOICES


class Decoration(models.Model):
    """装修记录模型"""
    project_name = models.CharField(max_length=100, verbose_name='项目名称', null=False, blank=False)
    constructor = models.CharField(max_length=100, verbose_name='施工方', null=False, blank=False)
    project_address = models.CharField(max_length=200, verbose_name='项目地址', null=True, blank=True)
    start_date = models.DateField(verbose_name='开工日期', null=False, blank=False)
    original_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='原价', null=True, blank=True)
    final_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='核后价', null=False, blank=False)
    reduced_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='核减金额', null=True, blank=True)
    
    def save(self, *args, **kwargs):
        # 自动计算核减金额
        if self.original_price and self.final_price:
            self.reduced_price = self.original_price - self.final_price
        super().save(*args, **kwargs)
    
    class Meta:
        verbose_name = '装修记录'
        verbose_name_plural = '装修记录'
        ordering = ['-id']


class CustomerCredit(models.Model):
    """客户账期模型"""
    proposal_date = models.DateField(verbose_name='提出日期', null=False, blank=False)
    site_date = models.DateField(verbose_name='现场日期', null=True, blank=True)
    customer_name = models.CharField(max_length=100, verbose_name='客户名称', null=False, blank=False)
    customer_type = models.CharField(max_length=50, verbose_name='客户类型', null=False, blank=False, default='普通客户', choices=[('普通客户', '普通客户'), ('代加工客户', '代加工客户')])
    salesperson = models.CharField(max_length=50, verbose_name='业务员', null=False, blank=False)
    work_content = models.CharField(max_length=50, verbose_name='工作内容', null=True, blank=True, choices=[('客户催款或复审', '客户催款或复审'), ('客户账期审核', '客户账期审核'), ('提升账期或额度', '提升账期或额度')])
    specific_content = models.CharField(max_length=50, verbose_name='具体内容', null=True, blank=True, choices=[('老客户重审', '老客户重审'), ('提升账期或额度', '提升账期或额度'), ('新客户账期', '新客户账期')])
    pre_survey = models.CharField(max_length=10, verbose_name='前期调查表', null=True, blank=True, choices=[('有', '有'), ('无', '无')])
    work_method = models.CharField(max_length=20, verbose_name='工作方式', null=True, blank=True, choices=[('刘总特批', '刘总特批'), ('现场审核', '现场审核'), ('内部流程', '内部流程')])
    result = models.CharField(max_length=100, verbose_name='结果', null=False, blank=False)
    # 单号 KQ-YYYYMM-序号，新增时由 after_save 钩子生成；历史单留空（NULL）。
    # 空值必须落 NULL 而不是空串：未来加唯一约束时历史空值不会互相撞（archive_no 先例）。
    credit_no = models.CharField('单号', max_length=20, null=True, blank=True, db_index=True)
    # 客户细分与客户评审的 customer_type 同档位，直通取值（方案定稿修正 2）；
    # 原两档 customer_type 保持不变，继续用于判断要不要去现场。表单层必填，历史单编辑时补选。
    customer_segment = models.CharField('客户细分', max_length=20, blank=True, default='')
    # 账期批准结果的结构化数值（P3）：穿行测试的「约定账期」建议值从这里取，
    # 实现 合同账期 vs 批准账期 vs 实际付款 三方比对。
    approved_terms_days = models.IntegerField('批准账期（天）', null=True, blank=True)
    approved_limit = models.DecimalField('批准额度（万元）', max_digits=14, decimal_places=2,
                                         null=True, blank=True)
    remarks = models.TextField(max_length=500, verbose_name='备注', null=True, blank=True)
    has_assessment_period = models.BooleanField(default=False, verbose_name='是否有业绩考核期')
    assessment_start_date = models.DateField(verbose_name='考核期开始日期', null=True, blank=True)
    assessment_end_date = models.DateField(verbose_name='考核期结束日期', null=True, blank=True)
    assessment_content = models.CharField(max_length=500, verbose_name='考核内容', null=True, blank=True, default='')

    class Meta:
        verbose_name = '客户账期'
        verbose_name_plural = '客户账期'
        ordering = ['-id']
        constraints = [
            # 单号唯一（审查 P0-8）：取号走 max+1 非原子，DB 无约束时并发可取到
            # 同一号并各自落库，下游对账无从发现。历史单 credit_no 为 NULL，
            # 条件约束让多条 NULL 共存（SQLite/PostgreSQL 的部分唯一索引语义）。
            models.UniqueConstraint(
                fields=['credit_no'],
                name='uniq_customer_credit_no',
                condition=Q(credit_no__isnull=False) & ~Q(credit_no=''),
            ),
        ]

    def delete(self, *args, **kwargs):
        """删除账期单时一并清理前期资料的物理文件（方案实现细节约束 7）。

        级联删除发生在 super().delete() 内部，届时拿不到文件路径，
        所以先取出再删。单条删除走 collector 不会调用本方法，
        但本系统的删除全部经 make_delete_view（单对象），覆盖即生效。
        """
        from django.db import transaction

        with transaction.atomic():
            for doc in self.docs.all():
                if doc.attachment:
                    doc.attachment.delete(save=False)
            return super().delete(*args, **kwargs)


def customer_credit_doc_upload_to(instance, filename):
    """前期资料附件上传路径：media/customer_credit_docs/<账期id>/<uuid>_<文件名>。"""
    import uuid
    from django.utils.text import get_valid_filename

    safe = get_valid_filename(filename)
    return f'customer_credit_docs/{instance.credit_id or 0}/{uuid.uuid4().hex[:8]}_{safe}'


class CustomerCreditDoc(models.Model):
    """客户账期·前期资料清单：现场前要收集的 6 项材料，逐项记状态与附件。

    单一数据源挂在账期单上（方案决策 3）：客户评审单经 source_credit 反查
    同一批记录做只读展示，账期与评审两处只是编辑入口不同，数据天然一致。
    """

    DOC_TYPES = [
        ('营业执照', '营业执照'),
        ('法人身份证', '法人身份证'),
        ('近两年财务报表', '近两年财务报表'),
        ('征信涉诉查询', '征信/涉诉查询'),
        ('担保资料', '担保资料'),
        ('其他', '其他'),
    ]
    STATUS = [
        ('未收集', '待处理'),
        ('已收集', '已提供'),
        ('不适用', '不适用'),
    ]

    credit = models.ForeignKey(
        CustomerCredit, verbose_name='客户账期单',
        on_delete=models.CASCADE, related_name='docs',
    )
    doc_type = models.CharField('资料类型', max_length=20, choices=DOC_TYPES)
    status = models.CharField('状态', max_length=10, choices=STATUS, default='未收集')
    collected_date = models.DateField('收集日期', null=True, blank=True)
    note = models.CharField('备注', max_length=300, blank=True, default='')
    attachment = models.FileField(
        '附件', upload_to=customer_credit_doc_upload_to, null=True, blank=True,
    )
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '前期资料'
        verbose_name_plural = '前期资料'
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['credit', 'doc_type'], name='uniq_credit_doc_type'),
        ]

    def __str__(self):
        return f'{self.credit_id} {self.doc_type}: {self.status}'


class CustomerComplaint(models.Model):
    """客户客诉模型"""
    customer_name = models.CharField(max_length=100, verbose_name='客户名称', null=False, blank=False)
    responsible_salesperson = models.CharField(max_length=50, verbose_name='责任业务员', null=False, blank=False)
    complaint_date = models.DateField(verbose_name='客诉申请日期', null=False, blank=False)
    terminal_customer = models.CharField(max_length=100, verbose_name='终端客户', null=True, blank=True)
    product_model = models.CharField(max_length=50, verbose_name='产品型号', null=True, blank=True)
    our_shipment = models.IntegerField(verbose_name='我司出货量', null=True, blank=True)
    customer_shipment = models.IntegerField(verbose_name='客户出货量', null=True, blank=True)
    complaint_description = models.TextField(verbose_name='客诉现象及客户诉求描述', null=True, blank=True)
    compensation_amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='客户诉求（赔偿金额）', null=True, blank=True)
    is_insured = models.BooleanField(verbose_name='是否报保险', null=True, blank=True)
    engineering_report = models.TextField(verbose_name='工程报告', null=True, blank=True)
    engineering_analysis = models.TextField(verbose_name='工程部分析原因报告', null=True, blank=True)
    missing_materials = models.CharField(max_length=200, verbose_name='欠缺材料', null=True, blank=True)
    complaint_status = models.CharField(max_length=20, verbose_name='客诉状态', null=False, blank=False, default='未完成', choices=[('未完成', '未完成'), ('处理中', '处理中'), ('已完成', '已完成')])
    follow_up_status = models.TextField(verbose_name='跟进情况', null=True, blank=True)
    # 跟进阶段（结构化统计用）：按关键词从 follow_up_status 归一，保留原始自由文本
    LEGAL_STAGE_CHOICES = [
        ('', '无'),
        ('内部处理', '内部处理'),
        ('保险理赔', '保险理赔'),
        ('协商中', '协商中'),
        ('准备诉讼', '准备诉讼'),
        ('诉讼中', '诉讼中'),
        ('已判决', '已判决'),
    ]
    legal_stage = models.CharField(
        max_length=20, blank=True, default='', verbose_name='跟进阶段',
        choices=LEGAL_STAGE_CHOICES,
    )
    remarks = models.TextField(verbose_name='备注', null=True, blank=True)

    # —— 闭环字段群（P2 客诉闭环）——
    closed_at = models.DateTimeField(verbose_name='闭环时间', null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='闭环人',
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name='closed_complaints',
    )
    closure_result = models.CharField(
        verbose_name='闭环结论', max_length=20, blank=True,
        choices=[('accepted', '客户接受'), ('partial', '部分接受'), ('rejected', '不接受')],
    )
    closure_note = models.TextField(verbose_name='闭环说明', blank=True)
    # SLA 承诺时限（小时），0 表示不考核
    sla_hours = models.PositiveIntegerField(verbose_name='SLA时限(小时)', default=0, help_text='0 表示不考核')

    def clean(self):
        """客诉状态必须由闭环动作推导，禁止在编辑表单或 API 中直接改为「已完成」。"""
        from django.core.exceptions import ValidationError
        if self.complaint_status == '已完成' and not self.closed_at:
            raise ValidationError({
                'complaint_status': '客诉状态不能直接改为「已完成」，请通过「闭环」操作完成',
            })

    class Meta:
        verbose_name = '客户客诉'
        verbose_name_plural = '客户客诉'
        ordering = ['-id']

    # —— 闭环 / SLA 便捷属性 ——
    @property
    def is_closed(self):
        return self.closed_at is not None

    @property
    def sla_deadline(self):
        """SLA 截止时间 = 客诉申请日期 00:00 + sla_hours 小时。"""
        if not self.complaint_date or not self.sla_hours:
            return None
        start = datetime.combine(self.complaint_date, time.min)
        if settings.USE_TZ:
            start = timezone.make_aware(start)
        return start + timedelta(hours=self.sla_hours)

    @property
    def sla_remaining(self):
        """距 SLA 截止的剩余 timedelta，已超时为负。"""
        deadline = self.sla_deadline
        if deadline is None:
            return None
        return deadline - timezone.now()

    @property
    def is_sla_overdue(self):
        if self.is_closed:
            return False
        remaining = self.sla_remaining
        return remaining is not None and remaining.total_seconds() < 0

    @property
    def sla_overdue_days(self):
        """超时天数（正数）；未超时或无截止时间返回 0。"""
        remaining = self.sla_remaining
        if self.is_closed or remaining is None:
            return 0
        seconds = remaining.total_seconds()
        if seconds >= 0:
            return 0
        return int((-seconds + 86399) // 86400)

    @property
    def closure_result_display(self):
        return dict(self._meta.get_field('closure_result').flatchoices).get(self.closure_result, '')

    @property
    def closure_timeline_steps(self):
        """闭环五步法时间线：受理登记 → 核查定责 → 处置方案 → 回复客户 → 闭环确认。

        仅「受理登记」与「闭环确认」有明确日期（complaint_date / closed_at），
        中间三步为流程占位，闭环前显示为 todo，闭环后显示为 done。
        """
        closed = self.is_closed
        steps = [
            ('受理登记', self.complaint_date.strftime('%Y-%m-%d') if self.complaint_date else '', 'done'),
            ('核查定责', '', 'done' if closed else 'todo'),
            ('处置方案', '', 'done' if closed else 'todo'),
            ('回复客户', '', 'done' if closed else 'todo'),
            (
                '闭环确认',
                timezone.localtime(self.closed_at).strftime('%Y-%m-%d %H:%M') if closed else '待操作',
                'done' if closed else 'current',
            ),
        ]
        return steps


class Regulation(models.Model):
    """制度及处罚模型"""
    issue_date = models.DateField(verbose_name='出文日期', null=False, blank=False)
    title = models.CharField(max_length=200, verbose_name='标题', null=False, blank=False)
    content = models.TextField(verbose_name='主要内容', null=False, blank=False)
    doc_no = models.CharField(max_length=200, verbose_name='文件编号', null=False, blank=False)
    
    class Meta:
        verbose_name = '制度及处罚'
        verbose_name_plural = '制度及处罚'
        ordering = ['-id']


class PriceEvaluation(models.Model):
    """核价模型"""
    project_category = models.CharField(max_length=50, verbose_name='项目分类', null=False, blank=False)
    proposing_department = models.CharField(max_length=50, verbose_name='项目提出部门', null=False, blank=False)
    proposer = models.CharField(max_length=50, verbose_name='提出人', null=False, blank=False)
    evaluation_content = models.TextField(verbose_name='核价内容', null=True, blank=True)
    supplier1_name = models.CharField(max_length=50, verbose_name='供应商1名称', null=True, blank=True)
    supplier1_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='供应商1报价', null=True, blank=True)
    supplier2_name = models.CharField(max_length=50, verbose_name='供应商2名称', null=True, blank=True)
    supplier2_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='供应商2报价', null=True, blank=True)
    supplier3_name = models.CharField(max_length=50, verbose_name='供应商3名称', null=True, blank=True)
    supplier3_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='供应商3报价', null=True, blank=True)
    internal_control_supplier = models.CharField(max_length=50, verbose_name='内控审核供应商', null=True, blank=True)
    internal_control_price = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='内控审核价', null=False, blank=False)
    
    def get_reduction_amount(self):
        """计算核减金额（取最高供应商报价与内控审核价的差额）"""
        prices = [p for p in [self.supplier1_price, self.supplier2_price, self.supplier3_price] if p is not None]
        if prices and self.internal_control_price:
            max_price = max(prices)
            return max_price - self.internal_control_price
        return 0
    
    class Meta:
        verbose_name = '核价'
        verbose_name_plural = '核价'
        ordering = ['-id']


class DailyRecord(models.Model):
    """每日记录模型"""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='daily_records',
        verbose_name='归属用户',
        null=False,
        blank=False,
        help_text='记录归属用户，查询/操作均按此字段隔离',
    )
    record_date = models.DateTimeField(verbose_name='日期及时间', null=False, blank=False, auto_now_add=True)
    department = models.CharField(max_length=50, verbose_name='提出部门/提出人', null=False, blank=False)
    work_content = models.TextField(verbose_name='工作内容', null=False, blank=False)
    due_date = models.DateField(verbose_name='截至日期', null=True, blank=True)
    status = models.CharField(max_length=10, verbose_name='工作状态', null=False, blank=False, choices=DAILY_STATUS_CHOICES, help_text='四态：未完成 / 进行中 / 受阻 / 完成')
    progress = models.IntegerField(verbose_name='工作进度', null=False, blank=False, default=0, help_text='0-100')
    # 关联项目只是一个名称标签，不引入跨用户的 WorkProject：项目、子任务、跟进
    # 全部随每日记录一起归属当前用户，查询一律从记录出发校验归属。
    project_name = models.CharField(max_length=100, verbose_name='关联项目', blank=True, default='')

    # —— 知识库沉淀（批次 3）：两问一起问，否则没法表达「沉淀，但只给自己看」——
    kb_enabled = models.BooleanField('沉淀到知识库', default=False)
    kb_visibility = models.CharField(
        '沉淀范围', max_length=10, default='private',
        choices=[('private', '仅自己可见'), ('public', '全员可见')],
        help_text='仅影响知识库里的可见范围，每日记录本身始终只有本人可见')
    kb_doc = models.ForeignKey(
        'knowledge_base.KnowledgeDocument', verbose_name='沉淀文档',
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name='daily_records',
        help_text='沉淀到知识库后的大纲节点；文档被删时置空（节点已随文档级联删除）')
    kb_synced_at = models.DateTimeField('沉淀时间', null=True, blank=True)

    class Meta:
        verbose_name = '每日记录'
        verbose_name_plural = '每日记录'
        ordering = ['-record_date']
        indexes = [
            models.Index(fields=['user', '-record_date'], name='idx_dailyrec_user_date'),
        ]


class DailySubtask(models.Model):
    """每日记录下的子任务（用户私有，随记录一起归属同一个人）。

    不建独立的「项目/成员」体系：子任务只能挂在本人记录下，父子两级也限制在
    同一条记录内。这样详情页一条记录就能读完「主线 → 子任务 → 跟进」，
    也不需要给项目另开一套权限。
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='daily_subtasks', verbose_name='归属用户',
    )
    record = models.ForeignKey(
        DailyRecord, on_delete=models.CASCADE,
        related_name='subtasks', verbose_name='所属每日记录',
    )
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='children', verbose_name='上级子任务',
    )
    title = models.CharField(max_length=200, verbose_name='子任务名称')
    status = models.CharField(
        max_length=10, verbose_name='状态', choices=DAILY_STATUS_CHOICES,
        default=DAILY_STATUS_CHOICES[0][0],
    )
    progress = models.IntegerField(verbose_name='进度', default=0)
    sort_order = models.PositiveIntegerField(verbose_name='排序', default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '每日记录子任务'
        verbose_name_plural = '每日记录子任务'
        ordering = ['sort_order', 'id']
        indexes = [models.Index(fields=['record', 'sort_order'], name='idx_dailysub_rec_order')]


class DailyFollowup(models.Model):
    """每日记录下的跟进记录（项目级或子任务级，用户私有）。

    source='record' 的那一条由「同步为项目跟进」维护：保存每日记录时更新同一条，
    不重复追加；手工「写跟进」写入 source='manual'。
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='daily_followups', verbose_name='归属用户',
    )
    record = models.ForeignKey(
        DailyRecord, on_delete=models.CASCADE,
        related_name='followups', verbose_name='所属每日记录',
    )
    subtask = models.ForeignKey(
        DailySubtask, on_delete=models.CASCADE, null=True, blank=True,
        related_name='followups', verbose_name='关联子任务',
    )
    content = models.TextField(verbose_name='跟进内容')
    status = models.CharField(max_length=10, verbose_name='跟进时状态', blank=True, default='')
    progress = models.IntegerField(verbose_name='跟进时进度', null=True, blank=True)
    source = models.CharField(max_length=16, verbose_name='来源', default='manual')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = '每日记录跟进'
        verbose_name_plural = '每日记录跟进'
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['record', '-created_at'], name='idx_dailypfu_rec_date')]


class MetalPrice(models.Model):
    """金属价格模型"""
    metal_name = models.CharField(max_length=50, verbose_name='金属名称', null=False, blank=False)
    price = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='价格', null=False, blank=False)
    unit = models.CharField(max_length=20, verbose_name='单位', null=False, blank=False)
    price_change = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='涨跌', null=True, blank=True)
    crawl_date = models.DateField(verbose_name='爬取日期', null=False, blank=False, auto_now_add=True)
    crawl_time = models.DateTimeField(verbose_name='爬取时间', null=False, blank=False, auto_now_add=True)
    
    class Meta:
        verbose_name = '金属价格'
        verbose_name_plural = '金属价格'
        ordering = ['-crawl_time']
        # 首页/看板每条请求都按 crawl_date 取当日或最近一批（审计 #20）；
        # AI 查走势按品名+日期区间取数，走复合索引（records.0023）
        indexes = [
            models.Index(fields=['crawl_date'], name='idx_metalprice_crawl_date'),
            models.Index(fields=['metal_name', 'crawl_date'],
                         name='idx_metalprice_name_date'),
        ]
        
    def __str__(self):
        return f"{self.metal_name} - {self.price} {self.unit} ({self.crawl_date})"


class InsuranceSubject(models.Model):
    """保险标的主档：一台车（车牌）或一个非车险险种（阶段 2 落库）。

    归一口径与 records.insurance_grouping.subject_of 完全一致：
    - 车险：plate 唯一（如 粤B8X66D），insurance_type 固定为「车险」；
    - 非车险：(kind, insurance_type) 唯一（如 财产一切险）。
    """

    KIND_CHOICES = [('car', '车险'), ('non_car', '非车险')]

    kind = models.CharField(max_length=20, choices=KIND_CHOICES, verbose_name='标的类型')
    label = models.CharField(max_length=100, verbose_name='标的名称')
    plate = models.CharField(max_length=20, blank=True, default='', verbose_name='车牌号')
    insurance_type = models.CharField(max_length=100, verbose_name='险种')
    department = models.CharField(max_length=50, blank=True, default='', verbose_name='默认部门')
    remarks = models.TextField(null=True, blank=True, verbose_name='备注')
    is_one_off = models.BooleanField(
        default=False, verbose_name='一次性保险',
        help_text='旅游意外、诉前保全、工程施工等不续保的标的，勾选后不再提醒续保',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '保险标的'
        verbose_name_plural = '保险标的'
        constraints = [
            models.UniqueConstraint(
                fields=['plate'], condition=~models.Q(plate=''),
                name='uniq_inssubject_plate',
            ),
            models.UniqueConstraint(
                fields=['kind', 'insurance_type'], condition=models.Q(kind='non_car'),
                name='uniq_inssubject_noncar_type',
            ),
        ]

    def __str__(self):
        return self.label


class InsurancePolicyYear(models.Model):
    """保单年度：标的一个截止年份下的全部保单条目汇总（冗余字段由明细重算）。"""

    subject = models.ForeignKey(
        InsuranceSubject, on_delete=models.CASCADE,
        related_name='policy_years', verbose_name='保险标的',
    )
    year = models.PositiveIntegerField(verbose_name='保单年度')
    start_date = models.DateField(verbose_name='保障开始')
    end_date = models.DateField(verbose_name='保障截止')
    premium = models.DecimalField(max_digits=12, decimal_places=2, default=0, verbose_name='保费合计')
    insurer = models.CharField(max_length=100, blank=True, default='', verbose_name='保司（归一）')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = '保单年度'
        verbose_name_plural = '保单年度'
        ordering = ['subject_id', 'year']
        constraints = [
            models.UniqueConstraint(
                fields=['subject', 'year'], name='uniq_inspolicyyear_subject_year',
            ),
        ]

    def __str__(self):
        return f'{self.subject.label} {self.year} 年度'


class Insurance(models.Model):
    """保险模型"""
    company_name = models.CharField(max_length=100, verbose_name='公司名称', null=False, blank=False)
    # 保司归一名称（由 insurance_grouping.normalize_insurer 回填，保留 company_name 原始值）
    canonical_name = models.CharField(max_length=100, blank=True, default='', verbose_name='保司（归一）')
    title = models.CharField(max_length=200, verbose_name='标题', null=False, blank=False)
    order_number = models.CharField(max_length=100, verbose_name='单号', null=True, blank=True)
    premium = models.DecimalField(max_digits=12, decimal_places=2, verbose_name='保费', null=False, blank=False)
    issue_date = models.DateField(verbose_name='签发日期', null=False, blank=False)
    end_date = models.DateField(verbose_name='截止日期', null=False, blank=False)
    department = models.CharField(max_length=50, verbose_name='部门', null=False, blank=False)
    remarks = models.TextField(verbose_name='备注', null=True, blank=True)
    # 阶段 2：标的/年度挂接（可空，由 insurance_services.attach_record 自动维护）
    subject = models.ForeignKey(
        InsuranceSubject, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='records', verbose_name='保险标的',
    )
    policy_year = models.ForeignKey(
        InsurancePolicyYear, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='records', verbose_name='保单年度',
    )
    
    @property
    def is_expired(self):
        """判断是否到期"""
        today = timezone.localdate()
        if self.end_date < today:
            return True
        return False
    
    @property
    def expired_days(self):
        """计算到期天数"""
        today = timezone.localdate()
        if self.end_date < today:
            days = (today - self.end_date).days
            return f"已到期{days}天"
        else:
            days = (self.end_date - today).days
            return f"还有{days}天到期"
    
    class Meta:
        verbose_name = '保险'
        verbose_name_plural = '保险'
        ordering = ['-id']


class Complaint(models.Model):
    """客诉模型"""
    # 诉讼五态（保持现有 choices 不变，避免存量数据迁移）
    PROGRESS_CHOICES = [('立案', '立案'), ('审理中', '审理中'), ('判决', '判决'), ('执行', '执行'), ('结案', '结案')]
    # 状态 → 对应日期字段名（状态推进时由视图自动回填，未覆盖到的状态为 None）
    PROGRESS_DATE_FIELD = {
        '立案': 'filed_at',
        '审理中': 'hearing_at',
        '判决': 'judgment_at',
        '执行': 'execution_at',
        '结案': 'closed_at',
    }

    dispute_type = models.CharField(max_length=100, verbose_name='纠纷类型', null=False, blank=False)
    plaintiff = models.CharField(max_length=100, verbose_name='原告', null=False, blank=False, default='')
    defendant = models.CharField(max_length=100, verbose_name='被告', null=False, blank=False)
    case_number = models.CharField(max_length=50, verbose_name='案号', null=False, blank=False)
    amount = models.DecimalField(max_digits=10, decimal_places=2, verbose_name='涉案金额（元）', null=False, blank=False)
    court = models.CharField(max_length=100, verbose_name='受理法院', null=False, blank=False)
    lawyer = models.CharField(max_length=50, verbose_name='代理律师', null=False, blank=False)
    progress = models.CharField(max_length=50, verbose_name='进度', null=False, blank=False, choices=PROGRESS_CHOICES)
    detailed_progress = models.TextField(verbose_name='详细进度', null=True, blank=True)
    remarks = models.TextField(verbose_name='备注', null=True, blank=True)

    # —— 五态关键日期（P3 诉讼时间线）：状态推进时自动回填 ——
    filed_at = models.DateField(verbose_name='立案日期', null=True, blank=True)
    hearing_at = models.DateField(verbose_name='开庭日期', null=True, blank=True)
    judgment_at = models.DateField(verbose_name='判决日期', null=True, blank=True)
    execution_at = models.DateField(verbose_name='执行日期', null=True, blank=True)
    closed_at = models.DateField(verbose_name='结案日期', null=True, blank=True)

    class Meta:
        verbose_name = '客诉'
        verbose_name_plural = '客诉'
        ordering = ['-id']

    def __str__(self):
        return f"{self.case_number} - {self.defendant}"

    # —— 诉讼时间线便捷属性 ——
    @property
    def answer_deadline(self):
        """答辩期截止 = 立案日期 + 15 天。"""
        return self.filed_at + timedelta(days=15) if self.filed_at else None

    @property
    def progress_date(self):
        """当前状态对应的日期字段值。"""
        field = self.PROGRESS_DATE_FIELD.get(self.progress)
        return getattr(self, field) if field else None

    @property
    def current_progress_days(self):
        """当前状态已持续天数（自该状态日期起算）。"""
        d = self.progress_date
        if not d:
            return None
        return (timezone.localdate() - d).days

    @property
    def timeline_steps(self):
        """供模板渲染的五态时间线数据：[(状态, 日期, 阶段), ...]。

        阶段：done=已完成, current=当前, todo=未到达。以 progress 在 choices 中的
        位置为分界点。
        """
        order = [c[0] for c in self.PROGRESS_CHOICES]
        try:
            current_idx = order.index(self.progress)
        except ValueError:
            current_idx = 0
        steps = []
        for idx, status in enumerate(order):
            field = self.PROGRESS_DATE_FIELD.get(status)
            d = getattr(self, field) if field else None
            if idx < current_idx:
                stage = 'done'
            elif idx == current_idx:
                stage = 'current'
            else:
                stage = 'todo'
            steps.append((status, d, stage))
        return steps


class OperationLog(models.Model):
    """操作留痕模型"""
    operation_time = models.DateTimeField(auto_now_add=True, verbose_name='操作时间')
    operator = models.CharField(max_length=100, verbose_name='操作人')
    # 操作人账号（用于聚合与追责）：operator 是**展示名**，可能记的是姓名，
    # 同一个人的操作会因入口不同被记成「张三」和「zhangsan」两条
    # （一致性审计 P0-2）。账号列不参与展示，只用于查询/统计分组。
    # 空值表示历史行或非登录来源（如 API Token 前的匿名 IP），聚合时回退到 operator。
    operator_username = models.CharField(
        max_length=150, blank=True, default="", db_index=True,
        verbose_name='操作人账号',
    )
    module_type = models.CharField(max_length=50, verbose_name='模块类型')
    operation_type = models.CharField(max_length=20, verbose_name='操作类型')
    object_identifier = models.CharField(max_length=200, verbose_name='对象标识')
    change_summary = models.TextField(verbose_name='变更摘要', null=True, blank=True)
    # 变更前/后字段快照（records.audit.snapshot 归一后的 JSON 安全字典）：
    # 新增仅 after、删除仅 before、编辑两者皆有；导出等无实体变更的动作为空。
    before_json = models.JSONField(verbose_name='变更前', null=True, blank=True)
    after_json = models.JSONField(verbose_name='变更后', null=True, blank=True)

    # 单条留痕最多展示的字段级变更项，避免大对象撑爆列表页
    MAX_DIFF_ITEMS = 50

    @property
    def change_diff(self):
        """字段级变更明细：[(字段名, 变更前, 变更后), ...]，仅含前后不一致的字段。

        新增（无 before）与删除（无 after）时，缺失的一侧为 None。
        无快照（导出等动作）返回空列表。
        """
        before = self.before_json or {}
        after = self.after_json or {}
        if not before and not after:
            return []
        diff = []
        for key in dict.fromkeys(list(before) + list(after)):
            old, new = before.get(key), after.get(key)
            if old != new:
                diff.append((key, old, new))
                if len(diff) >= self.MAX_DIFF_ITEMS:
                    break
        return diff

    class Meta:
        verbose_name = '操作留痕'
        verbose_name_plural = '操作留痕'
        ordering = ['-operation_time']
        # 留痕列表按时间倒序分页、且写入量在补齐创建留痕后上升（审计 #20 / #8）
        indexes = [
            models.Index(fields=['operation_time'], name='idx_oplog_time'),
            models.Index(fields=['module_type', 'operation_time'], name='idx_oplog_module_time'),
        ]


def _format_credit_limit(text, number):
    """额度展示值：原文优先；无原文时把 Decimal 万元格式化为「600 万元」。"""
    text = (text or '').strip()
    if text:
        return text
    if number is None:
        return ''
    return f'{number.normalize():f} 万元'


def customer_ledger_attachment_upload_to(instance, filename):
    """客户台账汇总附件上传路径：media/customer_ledgers/<编号或uuid>.pdf。

    全文只保留扩展名，避免原始文件名中的路径/中文/特殊字符进入存储路径；
    重名由 uuid 前缀保证，不覆盖历史文件。
    """
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    stem = f'ledger_{instance.archive_no or uuid.uuid4().hex[:12]}'
    return os.path.join('customer_ledgers', f'{stem}{ext}')


class CustomerType(models.Model):
    """客户类型字典：客户台账的类型标签，一客户可同时拥有多个类型。

    三档标准值与客户账期(customer_segment)/客户评审(customer_type)对齐：
    经销商 / 终端客户 / 代加工客户。用独立字典表 + 多对多，是因为
    「既是经销商又是代加工客户」是多值语义，单值字段无法表达；同时
    筛选/统计走结构化查询，新增类型无需改表结构。
    """

    name = models.CharField('类型名称', max_length=20, unique=True)
    sort_order = models.PositiveIntegerField('排序', default=0)

    class Meta:
        verbose_name = '客户类型'
        verbose_name_plural = '客户类型字典'
        ordering = ['sort_order', 'id']

    def __str__(self):
        return self.name


class CustomerLedger(models.Model):
    """客户台账：来源 Excel 31 列的结构化主数据 + 单条记录一个 PDF 汇总附件。

    字段设计原则：
    - 金额类同时保留「万元 Decimal」与「原文文本」：来源表大量出现“50万”、
      “实缴未披露/查不到”等非纯数字值，结构化值用于统计，原文用于审计追溯；
    - 档案编号唯一且可空：空值统一存 NULL，避免多条空字符串触发唯一约束；
    - 附件为单文件字段：营业执照、法人身份证、基本合同等扫描件合并为一个 PDF。
    """

    responsible_salesperson = models.CharField('责任业务', max_length=50, blank=True, default='')
    customer_name = models.CharField('客户名称', max_length=200)
    # 过渡期保留旧自由文本字段：历史脏值留档供人工复核，稳定后再移除。
    # verbose_name 保持"客户分类"以兼容 copilot 的字段标签识别，勿改为"客户分类(旧)"。
    customer_category = models.CharField('客户分类', max_length=50, blank=True, default='')
    # 规范化客户类型：一客户可多选（经销商/终端客户/代加工客户）。
    customer_types = models.ManyToManyField(
        CustomerType, verbose_name='客户类型', related_name='ledgers', blank=True,
    )
    legal_representative = models.CharField('法人姓名', max_length=50, blank=True, default='')
    address = models.CharField('地址', max_length=300, blank=True, default='')
    credit_code = models.CharField(
        '统一社会信用代码', max_length=50, blank=True, default='', db_index=True
    )

    registered_capital = models.DecimalField(
        '注册资金(万元)', max_digits=14, decimal_places=2, null=True, blank=True
    )
    registered_capital_text = models.CharField('注册资金原文', max_length=100, blank=True, default='')
    paid_in_capital = models.DecimalField(
        '实缴资金(万元)', max_digits=14, decimal_places=2, null=True, blank=True
    )
    paid_in_capital_text = models.CharField('实缴资金原文', max_length=100, blank=True, default='')
    company_status = models.CharField('公司现状', max_length=100, blank=True, default='')

    business_license = models.CharField('营业执照', max_length=100, blank=True, default='')
    payment_terms = models.CharField('账期', max_length=100, blank=True, default='')
    credit_limit = models.DecimalField(
        '额度(万元)', max_digits=14, decimal_places=2, null=True, blank=True
    )
    credit_limit_text = models.CharField('额度原文', max_length=100, blank=True, default='')
    change_date = models.DateField('变更时间', null=True, blank=True)

    basic_contract = models.CharField('基本合同', max_length=100, blank=True, default='')
    contract_sign_date = models.DateField('基本合同签订日期', null=True, blank=True)
    contract_issues = models.CharField('基本合同存在的问题', max_length=300, blank=True, default='')

    asset_guarantee = models.CharField('资产担保', max_length=100, blank=True, default='')
    legal_id_card = models.CharField('法代身份证', max_length=100, blank=True, default='')
    guarantor_id_card = models.CharField('担保人身份证', max_length=100, blank=True, default='')
    asset_guarantor = models.CharField('资产担保人', max_length=100, blank=True, default='')
    guaranteed_asset_detail = models.CharField('担保资产明细', max_length=300, blank=True, default='')
    asset_mortgaged = models.CharField('担保资产是否抵押', max_length=50, blank=True, default='')
    asset_guarantee_issues = models.CharField('资产担保存在的问题', max_length=300, blank=True, default='')

    contract_count = models.CharField('合同份数', max_length=50, blank=True, default='')
    handling_suggestion = models.CharField('处理建议', max_length=300, blank=True, default='')
    system_info = models.CharField('系统信息', max_length=200, blank=True, default='')
    location = models.CharField('位置', max_length=50, blank=True, default='')
    archive_no = models.CharField(
        '档案编号', max_length=50, unique=True, null=True, blank=True
    )
    archive_date = models.DateField('归档日期', null=True, blank=True)
    remarks = models.TextField('备注', blank=True, default='')

    attachment = models.FileField(
        '汇总附件(PDF)', upload_to=customer_ledger_attachment_upload_to,
        null=True, blank=True,
    )

    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '客户台账'
        verbose_name_plural = '客户台账'
        ordering = ['-id']

    def __str__(self):
        return self.customer_name

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 缓存「账期/额度」的加载态，save() 时对比出变更并写变更历史
        self._credit_baseline = self.credit_snapshot()

    def credit_snapshot(self):
        """账期与额度的业务展示快照：{'账期': str, '额度': str}。"""
        return {
            '账期': (self.payment_terms or '').strip(),
            '额度': _format_credit_limit(self.credit_limit_text, self.credit_limit),
        }

    def save(self, *args, **kwargs):
        # 档案编号为空串时统一落 NULL：唯一约束允许多个 NULL，但不允许多个 ''
        if self.archive_no is not None:
            self.archive_no = self.archive_no.strip() or None
        before = getattr(self, '_credit_baseline', None)
        is_new = self.pk is None
        source = getattr(self, '_credit_change_source', '')
        super().save(*args, **kwargs)

        after = self.credit_snapshot()
        if before is None:
            self._credit_baseline = after
            return
        if is_new:
            entries = [(field, '', value) for field, value in after.items() if value]
            source = source or '初始'
        else:
            entries = [
                (field, before.get(field, ''), value)
                for field, value in after.items()
                if before.get(field, '') != value
            ]
            source = source or '编辑'
        if entries:
            CustomerLedgerChangeLog.objects.bulk_create([
                CustomerLedgerChangeLog(
                    ledger=self, field=field, old_value=old, new_value=new, source=source,
                )
                for field, old, new in entries
            ])
        self._credit_baseline = after
        self._credit_change_source = ''

    @property
    def has_attachment(self):
        return bool(self.attachment)

    @property
    def attachment_basename(self):
        return os.path.basename(self.attachment.name) if self.attachment else ''

    @property
    def customer_type_names(self):
        """规范类型名称列表（按字典排序），供模板/导出展示。"""
        return list(self.customer_types.values_list('name', flat=True))

    @property
    def customer_type_label(self):
        """规范类型的展示文案；无类型时回退到旧字段，再回退到「—」。"""
        names = self.customer_type_names
        if names:
            return '/'.join(names)
        return (self.customer_category or '').strip() or '—'


class CustomerLedgerChangeLog(models.Model):
    """客户台账的账期/额度变更留痕：每次编辑或导入改动账期、额度各记一条。

    独立于操作留痕（records.OperationLog）：后者是整条记录的 before/after 快照，
    无法直接按「账期」「额度」渲染成一条可读的时间线。本表只记录这两个业务字段，
    用于详情页的变更历史，不做全字段审计。
    """

    ledger = models.ForeignKey(
        CustomerLedger, on_delete=models.CASCADE, related_name='credit_changes',
        verbose_name='客户台账',
    )
    field = models.CharField('变更字段', max_length=20)
    old_value = models.CharField('变更前', max_length=100, blank=True, default='')
    new_value = models.CharField('变更后', max_length=100, blank=True, default='')
    source = models.CharField('来源', max_length=20, blank=True, default='编辑')
    changed_at = models.DateTimeField('变更时间', default=timezone.now, db_index=True)

    class Meta:
        verbose_name = '账期/额度变更记录'
        verbose_name_plural = '账期/额度变更记录'
        ordering = ['-changed_at', '-id']
        indexes = [models.Index(fields=['ledger', 'changed_at'], name='idx_ledger_credit_time')]

    def __str__(self):
        return f'{self.ledger_id} {self.field}: {self.old_value} -> {self.new_value}'


# ============================================================================
# 客户评审：信用评价 / 定期考评 / 现场审核
# ----------------------------------------------------------------------------
# 三张表共用一张主表，用 review_type 区分：
#   credit  客户信用评价表（100 分，含财务基础数据录入）
#   review  客户定期考评表（100 分）
#   audit   客户现场审核表（不计分，四档判定）
#
# 为什么合并而不是三张表：三者的主体信息（客户、日期、经办人、状态）完全一致，
# 区别只在评分项。合并后列表页能在一个视图里按类型筛选，也便于「同一客户先审核、
# 再评价、后续定期考评」形成一条时间线。评分项差异用 item_scores / audit_verdicts
# 两个 JSON 字段承载，键与 records/credit_spec.py 的 item_key(组, 项) 一一对应。
# ============================================================================


class CustomerReview(models.Model):
    """客户评审单（信用评价 / 定期考评 / 现场审核）。"""

    TYPE_CREDIT = 'credit'
    TYPE_REVIEW = 'review'
    TYPE_AUDIT = 'audit'
    REVIEW_TYPES = [
        (TYPE_CREDIT, '客户信用评价'),
        (TYPE_REVIEW, '客户定期考评'),
        (TYPE_AUDIT, '客户现场审核'),
    ]

    CUSTOMER_TYPES = [('经销商', '经销商'), ('终端客户', '终端客户'), ('代加工客户', '代加工客户')]

    review_type = models.CharField('表单类型', max_length=20, choices=REVIEW_TYPES,
                                   default=TYPE_CREDIT, db_index=True)
    review_no = models.CharField('表单编号', max_length=50, blank=True, default='')
    customer_name = models.CharField('客户全称', max_length=100, db_index=True)
    customer_code = models.CharField('客户编码', max_length=50, blank=True, default='')
    customer_type = models.CharField('客户类型', max_length=20, choices=CUSTOMER_TYPES,
                                     default='经销商')
    review_date = models.DateField('表单日期')

    # —— 各表差异化表头字段（按 review_type 显示，未涉及的留空）——
    period = models.CharField('考评周期', max_length=50, blank=True, default='',
                              help_text='如「2026 年度」「2026 年第 3 季度」')
    settle_method = models.CharField('结算方式', max_length=50, blank=True, default='')
    region = models.CharField('合作区域', max_length=50, blank=True, default='')
    prev_grade = models.CharField('原信用等级', max_length=20, blank=True, default='')
    prev_limit = models.DecimalField('原授信额度（万元）', max_digits=14, decimal_places=2,
                                     null=True, blank=True)
    apply_no = models.CharField('对应申请编号', max_length=50, blank=True, default='')
    # 来源账期单（发起评审）：SET_NULL——评审单是审计凭证，账期单删除后凭快照独立存活，
    # 仅失去「关联评审」反查入口（方案定稿修正 3）。快照字段（customer_name 等）在本表自持。
    source_credit = models.ForeignKey(
        'CustomerCredit', verbose_name='来源账期单',
        null=True, blank=True, on_delete=models.SET_NULL, related_name='reviews',
    )
    audit_address = models.CharField('审核地址', max_length=200, blank=True, default='')
    companion = models.CharField('陪同人员', max_length=100, blank=True, default='')

    # —— 财务基础数据（万元）——
    total_assets = models.DecimalField('资产总额', max_digits=14, decimal_places=2, null=True, blank=True)
    total_liabilities = models.DecimalField('负债总额', max_digits=14, decimal_places=2, null=True, blank=True)
    current_assets = models.DecimalField('流动资产', max_digits=14, decimal_places=2, null=True, blank=True)
    current_liabilities = models.DecimalField('流动负债', max_digits=14, decimal_places=2, null=True, blank=True)
    inventory = models.DecimalField('存货', max_digits=14, decimal_places=2, null=True, blank=True)
    accounts_receivable = models.DecimalField('应收账款', max_digits=14, decimal_places=2, null=True, blank=True)
    cash = models.DecimalField('货币资金', max_digits=14, decimal_places=2, null=True, blank=True)
    interest_debt = models.DecimalField('有息负债', max_digits=14, decimal_places=2, null=True, blank=True)
    revenue = models.DecimalField('营业收入（本期）', max_digits=14, decimal_places=2, null=True, blank=True)
    prev_revenue = models.DecimalField('营业收入（上期）', max_digits=14, decimal_places=2, null=True, blank=True)
    net_profit = models.DecimalField('净利润', max_digits=14, decimal_places=2, null=True, blank=True)
    operating_cash_flow = models.DecimalField('经营活动现金流量净额', max_digits=14, decimal_places=2,
                                              null=True, blank=True)

    # —— 由基础数据算出的比率（保存时重算并落库，便于列表检索与历史留档）——
    # 落库而不是每次现算：财务数据一经保存即成为当期结论的依据，后续改了基础数据
    # 也不应悄悄改变已出具的评价结果。
    net_assets = models.DecimalField('净资产', max_digits=14, decimal_places=2, null=True, blank=True)
    debt_ratio = models.DecimalField('资产负债率（%）', max_digits=8, decimal_places=2, null=True, blank=True)
    current_ratio = models.DecimalField('流动比率', max_digits=8, decimal_places=2, null=True, blank=True)
    quick_ratio = models.DecimalField('速动比率', max_digits=8, decimal_places=2, null=True, blank=True)
    cash_ratio = models.DecimalField('现金比率', max_digits=8, decimal_places=2, null=True, blank=True)
    ar_turnover = models.DecimalField('应收账款周转率（次）', max_digits=8, decimal_places=2, null=True, blank=True)
    revenue_growth = models.DecimalField('营业收入增长率（%）', max_digits=8, decimal_places=2, null=True, blank=True)
    net_margin = models.DecimalField('净利润率（%）', max_digits=8, decimal_places=2, null=True, blank=True)
    cash_debt_ratio = models.DecimalField('经营现金流/有息负债（%）', max_digits=8, decimal_places=2,
                                          null=True, blank=True)

    # —— 评分结果 ——
    item_scores = models.JSONField('评分明细', default=dict, blank=True,
                                   help_text='{"g0i0": 5, ...}，键对应评分规则中的组/项序号')
    total_score = models.DecimalField('合计得分', max_digits=6, decimal_places=1, default=0)
    grade = models.CharField('评定等级', max_length=20, blank=True, default='')

    # —— 现场审核结果 ——
    audit_verdicts = models.JSONField('审核判定', default=dict, blank=True,
                                      help_text='{"r0": "符合", ...}')
    audit_notes = models.JSONField('审核情况说明', default=dict, blank=True,
                                   help_text='{"r0": "现场查看证照原件，编号 ...", ...}')
    audit_conclusion = models.CharField('审核结论', max_length=20, blank=True, default='')

    # —— 结论与授信 ——
    conclusion = models.TextField('结论与整改要求', blank=True, default='')
    credit_limit = models.DecimalField('建议信用额度（万元）', max_digits=14, decimal_places=2,
                                       null=True, blank=True)
    credit_days = models.IntegerField('建议信用期限（天）', null=True, blank=True)
    reviewer = models.CharField('编制人', max_length=50, blank=True, default='')
    approver = models.CharField('审批人', max_length=50, blank=True, default='')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='创建人', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='customer_reviews',
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '客户评审'
        verbose_name_plural = '客户评审'
        ordering = ['-review_date', '-id']
        indexes = [
            models.Index(fields=['review_type', 'review_date'], name='idx_review_type_date'),
            models.Index(fields=['customer_name'], name='idx_review_customer'),
        ]

    def __str__(self):
        return f'{self.get_review_type_display()} - {self.customer_name}'

    @property
    def title(self):
        return self.get_review_type_display()

    @property
    def is_scored(self):
        return self.review_type in (self.TYPE_CREDIT, self.TYPE_REVIEW)

    @property
    def needs_finance(self):
        """只有信用评价表需要录财务基础数据。"""
        return self.review_type == self.TYPE_CREDIT

    @property
    def grade_tone(self):
        """等级对应的颜色语义，模板里拼 status-badge 用。"""
        return {'A': 'success', 'B': 'info', 'C': 'warning', 'D': 'danger'}.get(
            (self.grade or '')[:1], 'default'
        )


class PaymentWalkthrough(models.Model):
    """客户 / 供应商付款穿行测试。

    一笔业务从采购申请走到记账，逐环节确认控制点是否真的执行。
    样本以 JSON 存储（samples 字段），因为一个测试的样本笔数不固定，
    每笔样本都要走 8 个控制点；拆成三张表反而让一次录入要做十几条插入。
    """

    PAYEE_TYPES = [('供应商', '供应商'), ('客户', '客户')]

    test_no = models.CharField('测试编号', max_length=50, blank=True, default='')
    payee_name = models.CharField('被测试对象', max_length=100, db_index=True)
    payee_type = models.CharField('对象类型', max_length=20, choices=PAYEE_TYPES, default='供应商')
    period_start = models.DateField('测试期间起')
    period_end = models.DateField('测试期间止')
    test_date = models.DateField('测试执行日期')

    sample_method = models.CharField('抽样方法', max_length=30, blank=True, default='随机抽样')
    population_size = models.IntegerField('总体笔数', null=True, blank=True)
    sample_size = models.IntegerField('抽样笔数', null=True, blank=True)

    # 账期执行核对：表头记「与被测试对象约定的账期」，样本可逐笔覆盖
    terms_text = models.CharField('账期约定', max_length=100, blank=True, default='')
    terms_days = models.IntegerField('约定账期天数', null=True, blank=True)
    terms_base = models.CharField('账期起算口径', max_length=20, blank=True, default='验收日')

    samples = models.JSONField('样本明细', default=list, blank=True)
    conclusion = models.CharField('测试结论', max_length=20, blank=True, default='')
    defect_summary = models.TextField('缺陷汇总', blank=True, default='')
    suggestion = models.TextField('整改建议', blank=True, default='')

    tester = models.CharField('测试人', max_length=50, blank=True, default='')
    reviewer = models.CharField('复核人', max_length=50, blank=True, default='')

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name='创建人', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='payment_walkthroughs',
    )
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '付款穿行测试'
        verbose_name_plural = '付款穿行测试'
        ordering = ['-test_date', '-id']
        indexes = [models.Index(fields=['payee_name'], name='idx_walkthrough_payee')]

    def __str__(self):
        return f'穿行测试 - {self.payee_name}'

    @property
    def conclusion_tone(self):
        return {'有效': 'success', '基本有效': 'info', '部分有效': 'warning', '无效': 'danger'}.get(
            self.conclusion, 'default'
        )
