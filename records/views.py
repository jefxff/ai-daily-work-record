from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.http import HttpResponse, JsonResponse, HttpResponseBadRequest, HttpResponseForbidden, Http404
from django.views.decorators.http import require_POST
from django.template.loader import render_to_string
from django.db import transaction
from django.db.models import Count, F, Q
from django.db.models.functions import TruncDate
from datetime import date, datetime, timedelta
import json
from .models import Decoration, CustomerCredit, CustomerComplaint, CustomerCreditDoc, CustomerLedger, CustomerType, Regulation, PriceEvaluation, DailyRecord, DailySubtask, DailyFollowup, MetalPrice, Insurance, Complaint, OperationLog
from .forms import DecorationForm, CustomerCreditForm, CustomerComplaintForm, CustomerComplaintClosureForm, CustomerLedgerForm, RegulationForm, PriceEvaluationForm, InsuranceForm, ComplaintForm
from . import audit_vocab
from .audit import log_operation, snapshot
from .crud import make_delete_view, make_export_view, make_form_view, make_list_view
from . import insurance_grouping, insurance_services
from . import daily_status
from . import stats as record_stats
from . import customer_ledger_import as ledger_io
from . import complaint_io
from . import complaint_weekly
from django.utils import timezone
from accounts.decorators import perm_required, require_any_module
from accounts.services import has_perm, visible_modules
from attachments import services as attachment_services
from knowledge_base.models import KnowledgeDocument
from samples.models import Sample, Partner
from archive.models import Archive

import logging

logger = logging.getLogger(__name__)

# 页面视图已按职责拆分（复核报告 ARC-03），此处 re-export 保证 URL / 模板引用零改动
from .view_common import _get_my_record, _is_ajax, _modal_detail, _my_daily_records, _weekly_trend
from .views_dashboard import dashboard
from .views_home import home
from .views_search import search


# 装修记录视图
decoration_list = make_list_view(
    perm_module='decoration', template_name='records/decoration_list.html',
    page_var='decorations', model=Decoration,
    search_fields=['project_name', 'constructor', 'project_address'],
    filters=[('constructor', 'constructor')],
    filter_options={'constructors': 'constructor'},
)

# 新增/编辑视图（工厂统一实现：权限校验 + AJAX 弹窗双模式 + 操作留痕）
decoration_add, decoration_edit = make_form_view(
    model=Decoration, form_class=DecorationForm, perm_module='decoration',
    log_label='装修', summary_label='装修记录', display_field='project_name',
    redirect_name='decoration_list', template_name='records/decoration_form.html',
    title_add='新增装修记录', title_edit='编辑装修记录',
)

decoration_export = make_export_view(
    model=Decoration, perm_module='decoration', sheet_title='装修记录', log_label='装修',
    filename_base='装修记录', empty_text='当前无装修记录，无法导出Excel',
    headers=['项目名称', '施工方', '项目地址', '开工日期', '原价', '核后价', '核减金额'],
    row_values=lambda obj, serial: [
        obj.project_name, obj.constructor, obj.project_address or '',
        obj.start_date.strftime('%Y-%m-%d') if obj.start_date else '',
        obj.original_price or 0, obj.final_price or 0, obj.reduced_price or 0,
    ],
)


# 客户账期视图
customer_credit_list = make_list_view(
    perm_module='customer_credit', template_name='records/customer_credit_list.html',
    page_var='credits', model=CustomerCredit,
    search_fields=['customer_name', 'salesperson', 'work_content'],
    filters=[
        ('customer_name', 'customer_name__icontains'),
        ('customer_type', 'customer_type'),
        ('salesperson', 'salesperson'),
        ('specific_content', 'specific_content'),
        ('work_method', 'work_method'),
    ],
    filter_options={'salespersons': 'salesperson'},
    extra_context={
        'specific_content_choices': [('老客户重审', '老客户重审'), ('提升账期或额度', '提升账期或额度'), ('新客户账期', '新客户账期')],
        'work_method_choices': [('刘总特批', '刘总特批'), ('现场审核', '现场审核'), ('内部流程', '内部流程')],
        'customer_type_choices': [('普通客户', '普通客户'), ('代加工客户', '代加工客户')],
    },
)

def _credit_roster(request):
    """历史客户名册（账期表单 datalist）：名称 + 细分 + 业务员，按名称去重。"""
    rows = (
        CustomerCredit.objects.exclude(customer_name='')
        .order_by('customer_name', '-id')
        .values('customer_name', 'customer_segment', 'salesperson')
    )
    seen, roster = set(), []
    for row in rows:
        if row['customer_name'] in seen:
            continue
        seen.add(row['customer_name'])
        roster.append(row)
    return {'customer_roster': roster}


def _credit_after_save(obj, created):
    """新增时生成 KQ- 单号；credit_no 空串统一转 NULL（archive_no 先例）。

    取号走 ``assign_serial``（审查 P0-8）：DB 上已有条件唯一约束，撞号时
    重新取号而不是抛 500。重试仍失败时不再阻断新增——单号留空并在日志里
    留痕，业务上可后续补号（条件约束允许多条 NULL 共存）。
    """
    from .serials import assign_serial

    if created and not obj.credit_no:
        try:
            assign_serial(obj, 'credit_no', 'KQ')
        except RuntimeError:
            logger.exception('账期单 #%s 单号分配失败，留空待补', obj.pk)
            obj.credit_no = None
            obj.save(update_fields=['credit_no'])
    elif obj.credit_no == '':
        obj.credit_no = None
        obj.save(update_fields=['credit_no'])


customer_credit_add, customer_credit_edit = make_form_view(
    model=CustomerCredit, form_class=CustomerCreditForm, perm_module='customer_credit',
    log_label='客户账期', display_field='customer_name',
    redirect_name='customer_credit_list', template_name='records/customer_credit_form.html',
    title_add='新增客户账期', title_edit='编辑客户账期',
    after_save=_credit_after_save, extra_context=_credit_roster,
)

customer_credit_export = make_export_view(
    model=CustomerCredit, perm_module='customer_credit', sheet_title='客户账期', log_label='客户账期',
    filename_base='客户账期', empty_text='当前无客户账期记录，无法导出Excel',
    headers=['提出日期', '现场日期', '客户名称', '客户类型', '业务员', '工作内容', '具体内容', '前期调查表', '工作方式', '结果', '备注', '是否有业绩考核期', '考核期开始日期', '考核期结束日期', '考核内容'],
    row_values=lambda obj, serial: [
        obj.proposal_date.strftime('%Y-%m-%d') if obj.proposal_date else '',
        obj.site_date.strftime('%Y-%m-%d') if obj.site_date else '',
        obj.customer_name, obj.customer_type, obj.salesperson,
        obj.work_content or '', obj.specific_content or '', obj.pre_survey or '',
        obj.work_method or '', obj.result, obj.remarks or '',
        '是' if obj.has_assessment_period else '否',
        obj.assessment_start_date.strftime('%Y-%m-%d') if obj.assessment_start_date else '',
        obj.assessment_end_date.strftime('%Y-%m-%d') if obj.assessment_end_date else '',
        obj.assessment_content or '',
    ],
)


def _inject_attachment_counts(objs, request):
    """列表页行钩子：批量注入每行的附件数量（见 attachments.services.inject_counts）。"""
    attachment_services.inject_counts(objs)


# 客户客诉视图
customer_complaint_list = make_list_view(
    perm_module='customer_complaint', template_name='records/customer_complaint_list.html',
    page_var='complaints', model=CustomerComplaint,
    search_fields=['customer_name', 'responsible_salesperson', 'product_model', 'complaint_description'],
    filters=[
        ('customer_name', 'customer_name__icontains'),
        ('responsible_salesperson', 'responsible_salesperson'),
        ('product_model', 'product_model'),
        ('is_insured', 'is_insured', lambda v: v == 'true'),
        ('complaint_status', 'complaint_status'),
    ],
    filter_options={'responsible_salespersons': 'responsible_salesperson', 'product_models': 'product_model'},
    extra_context={'complaint_status_choices': [('未完成', '未完成'), ('处理中', '处理中'), ('已完成', '已完成')]},
    row_hook=_inject_attachment_counts,
)

customer_complaint_add, customer_complaint_edit = make_form_view(
    model=CustomerComplaint, form_class=CustomerComplaintForm, perm_module='customer_complaint',
    log_label='客户客诉', display_field='customer_name',
    redirect_name='customer_complaint_list', template_name='records/customer_complaint_form.html',
    title_add='新增客户客诉', title_edit='编辑客户客诉',
)

customer_complaint_export = make_export_view(
    model=CustomerComplaint, perm_module='customer_complaint', sheet_title='客户客诉', log_label='客户客诉',
    filename_base='客户客诉', empty_text='当前无客户客诉记录，无法导出Excel',
    headers=['客户名称', '责任业务员', '客诉申请日期', '终端客户', '产品型号', '我司出货量', '客户出货量', '客诉现象及客户诉求描述', '客户诉求（赔偿金额）', '是否报保险', '工程报告', '工程部分析原因报告', '欠缺材料', '客诉状态', '跟进情况', '闭环结论', '闭环时间', '闭环人', '备注'],
    row_values=lambda obj, serial: [
        obj.customer_name, obj.responsible_salesperson,
        obj.complaint_date.strftime('%Y-%m-%d') if obj.complaint_date else '',
        obj.terminal_customer or '', obj.product_model or '',
        obj.our_shipment or 0, obj.customer_shipment or 0,
        obj.complaint_description or '', obj.compensation_amount or 0,
        '是' if obj.is_insured else '否', obj.engineering_report or '',
        obj.engineering_analysis or '', obj.missing_materials or '',
        obj.complaint_status, obj.follow_up_status or '',
        obj.closure_result_display,
        obj.closed_at.strftime('%Y-%m-%d %H:%M') if obj.closed_at else '',
        str(obj.closed_by) if obj.closed_by else '',
        obj.remarks or '',
    ],
)


@perm_required("customer_complaint", "read")
def customer_detail(request, pk):
    """客户详情视图（已取消 AJAX 弹窗，一律整页渲染）"""
    # 获取客户客诉信息
    complaint = get_object_or_404(CustomerComplaint, pk=pk)

    # 可以在这里添加其他相关信息的查询，比如该客户的其他客诉记录等
    other_complaints = CustomerComplaint.objects.filter(customer_name=complaint.customer_name).exclude(id=pk)

    context = {
        'complaint': complaint,
        'other_complaints': other_complaints,
        **attachment_services.panel_context(request, complaint),
    }
    return render(request, 'records/customer_detail.html', context)


@perm_required("customer_complaint", "update")
@require_POST
def customer_complaint_close(request, pk):
    """客诉闭环操作：写入闭环结论/说明，自动回填闭环时间与闭环人。

    闭环动作同步将 complaint_status 置为「已完成」、follow_up_status 置为「已闭环」，
    并记录操作留痕、触发闭环通知（通知失败不影响主流程）。
    """
    complaint = get_object_or_404(CustomerComplaint, pk=pk)
    form = CustomerComplaintClosureForm(request.POST)
    if not form.is_valid():
        return redirect('customer_detail', pk=pk)

    before_snap = snapshot(complaint)
    complaint.closure_result = form.cleaned_data['closure_result']
    complaint.closure_note = form.cleaned_data['closure_note']
    complaint.closed_at = timezone.now()
    complaint.closed_by = request.user
    # 状态由闭环动作推导：闭环即已完成
    complaint.complaint_status = '已完成'
    complaint.follow_up_status = '已闭环'
    complaint.save()
    log_operation(
        request, '客户客诉', '状态变更', f'[客户客诉]下的记录#{complaint.id}',
        f'客诉闭环: {complaint.customer_name}（结论：{complaint.get_closure_result_display()}）',
        before=before_snap, after=snapshot(complaint),
    )

    # 通知接入：闭环告知登记人与责任业务员（业务员为文本字段，无法精确匹配用户，
    # 故仅通知当前操作人；若后续业务员关联用户表可扩展收件人）
    try:
        from notifications.services import emit
        emit('complaint_closed', recipient=request.user,
             context={
                 'customer_name': complaint.customer_name,
                 'closed_at': timezone.localtime(complaint.closed_at).strftime('%Y-%m-%d %H:%M'),
                 'closure_result': complaint.get_closure_result_display(),
                 'closed_by': request.user.get_username(),
                 'closure_note': complaint.closure_note or '',
             },
             link=f'/customer_detail/{complaint.pk}/')
    except Exception:
        logger.exception("客诉闭环通知发送失败")

    return redirect('customer_detail', pk=pk)


# 制度及处罚视图
regulation_list = make_list_view(
    perm_module='regulation', template_name='records/regulation_list.html',
    page_var='regulations', model=Regulation,
    search_fields=['title', 'content', 'doc_no'],
)

regulation_add, regulation_edit = make_form_view(
    model=Regulation, form_class=RegulationForm, perm_module='regulation',
    log_label='制度及处罚', display_field='title',
    redirect_name='regulation_list', template_name='records/regulation_form.html',
    title_add='新增制度及处罚', title_edit='编辑制度及处罚',
)

regulation_export = make_export_view(
    model=Regulation, perm_module='regulation', sheet_title='制度及处罚', log_label='制度及处罚',
    filename_base='制度及处罚', empty_text='当前无制度及处罚记录，无法导出Excel', column_width=30,
    headers=['出文日期', '标题', '主要内容', '文件编号'],
    row_values=lambda obj, serial: [
        obj.issue_date.strftime('%Y-%m-%d') if obj.issue_date else '',
        obj.title, obj.content or '', obj.doc_no,
    ],
)


@perm_required("regulation", "read")
def regulation_detail(request, pk):
    """制度详情视图"""
    # 获取制度信息
    regulation = get_object_or_404(Regulation, pk=pk)
    context = {'regulation': regulation}
    if _is_ajax(request):
        return _modal_detail(request, 'records/_regulation_detail_modal.html', context)
    return render(request, 'records/regulation_detail.html', context)


# 核价视图
price_evaluation_list = make_list_view(
    perm_module='price_evaluation', template_name='records/price_evaluation_list.html',
    page_var='evaluations', model=PriceEvaluation,
    search_fields=['project_category', 'proposing_department', 'proposer', 'evaluation_content'],
)

# 核价留痕摘要展示 project_category（原实现误引不存在的 project_name，提交后 500，已顺手修正）
price_evaluation_add, price_evaluation_edit = make_form_view(
    model=PriceEvaluation, form_class=PriceEvaluationForm, perm_module='price_evaluation',
    log_label='核价', display_field='project_category',
    redirect_name='price_evaluation_list', template_name='records/price_evaluation_form.html',
    title_add='新增核价', title_edit='编辑核价',
)

price_evaluation_export = make_export_view(
    model=PriceEvaluation, perm_module='price_evaluation', sheet_title='核价', log_label='核价',
    filename_base='核价', empty_text='当前无核价记录，无法导出Excel',
    headers=['项目分类', '项目提出部门', '提出人', '核价内容', '供应商1名称', '供应商1报价', '供应商2名称', '供应商2报价', '供应商3名称', '供应商3报价', '内控审核供应商', '内控审核价'],
    row_values=lambda obj, serial: [
        obj.project_category, obj.proposing_department, obj.proposer,
        obj.evaluation_content or '', obj.supplier1_name or '', obj.supplier1_price or 0,
        obj.supplier2_name or '', obj.supplier2_price or 0,
        obj.supplier3_name or '', obj.supplier3_price or 0,
        obj.internal_control_supplier or '', obj.internal_control_price,
    ],
)


# 每日记录视图
def _clamp_progress(raw, default=0):
    try:
        return max(0, min(100, int(raw)))
    except (TypeError, ValueError):
        return default


def _progress_for_status(status, raw, default=0):
    """状态带出进度，与主表单 applyStatus 同一口径。

    三个固定态（未完成/受阻/完成）的进度由状态唯一确定；
    「进行中」保留手填值，只有落在 0/100 两个端点时才落到 50。
    服务端兜底，脚本未执行或绕过前端提交也不会存下「完成 0%」这类组合。
    """
    progress = _clamp_progress(raw, default)
    if status == daily_status.STATUS_DOING:
        return 50 if progress in (0, 100) else progress
    preset = daily_status.default_progress(status)
    return preset if preset is not None else progress


def _subtasks_from_post(request):
    """把表单里的并行数组还原成行，校验失败时原样带回，不让用户重填子任务。"""
    ids = request.POST.getlist('subtask_id[]')
    titles = request.POST.getlist('subtask_title[]')
    statuses = request.POST.getlist('subtask_status[]')
    progresses = request.POST.getlist('subtask_progress[]')
    parents = request.POST.getlist('subtask_parent[]')
    rows = []
    for i, title in enumerate(titles):
        if not (title or '').strip():
            continue
        status = statuses[i] if i < len(statuses) and statuses[i] in daily_status.STATUS_VALUES else daily_status.STATUS_TODO
        rows.append({
            'id': ids[i] if i < len(ids) else '',
            'title': title.strip(),
            'status': status,
            'progress': _progress_for_status(status, progresses[i] if i < len(progresses) else 0),
            'parent': parents[i] if i < len(parents) else '',
        })
    return rows


def _sync_subtasks_from_form(request, record):
    """保存子任务行：有 id 的更新、新增的创建、被删掉的行移除。全部限定在本人记录内。"""
    existing = {obj.pk: obj for obj in DailySubtask.objects.filter(record=record, user=request.user)}
    seen = set()
    for order, row in enumerate(_subtasks_from_post(request)):
        obj = None
        if row['id'].isdigit():
            obj = existing.get(int(row['id']))
        parent = None
        if row['parent'].isdigit():
            parent = existing.get(int(row['parent']))
        fields = {
            'title': row['title'], 'status': row['status'],
            'progress': row['progress'], 'sort_order': order,
            'parent': parent,
        }
        if obj:
            for key, value in fields.items():
                setattr(obj, key, value)
            obj.save(update_fields=list(fields) + ['updated_at'])
        else:
            obj = DailySubtask.objects.create(user=request.user, record=record, **fields)
        seen.add(obj.pk)
    DailySubtask.objects.filter(record=record, user=request.user).exclude(pk__in=seen).delete()


def _sync_project_followup(request, record, enabled):
    """勾选「同步为项目跟进」时维护 source=record 的那一条，编辑不会重复追加。"""
    if not enabled:
        return
    content = (record.work_content or '').strip()
    if not content:
        return
    followup = DailyFollowup.objects.filter(
        record=record, user=request.user, source='record').first()
    if followup:
        followup.content = content
        followup.status = record.status
        followup.progress = record.progress
        followup.subtask = None
        followup.save(update_fields=['content', 'status', 'progress', 'subtask'])
    else:
        DailyFollowup.objects.create(
            user=request.user, record=record, content=content,
            status=record.status, progress=record.progress, source='record')


def _form_subtask_rows(record):
    """编辑页把子任务模型拍平成与校验失败回显一致的行字典。"""
    return [{
        'id': task.pk, 'title': task.title, 'status': task.status,
        'progress': task.progress, 'parent': task.parent_id or '',
    } for task in record.subtasks.all()]


def _daily_form_extras(request):
    """表单里「关联项目」的输入建议：只取本人已用过的名称，不建共享项目表。"""
    return {
        'project_options': list(DailyRecord.objects.filter(user=request.user)
                                .exclude(project_name='')
                                .order_by('project_name')
                                .values_list('project_name', flat=True).distinct()[:30])
    }


def _daily_detail_context(record):
    """详情页共用的两块数据：子任务与合并时间线。归属由 record 已经校验过。"""
    subtasks = list(DailySubtask.objects.filter(
        record=record, user=record.user).select_related('parent').order_by('sort_order', 'id'))
    followups = list(DailyFollowup.objects.filter(
        record=record, user=record.user).select_related('subtask'))
    # 关联项目的进度取顶层子任务均值；没有子任务时沿用记录本身的进度。
    top = [t for t in subtasks if t.parent_id is None]
    project_progress = (round(sum(t.progress for t in top) / len(top))
                        if top else record.progress)
    return {
        'subtasks': subtasks,
        'followups': followups,
        'subtask_count': len(subtasks),
        'project_progress': project_progress,
        'status_choices': daily_status.STATUS_CHOICES,
    }


@perm_required("daily_record", "create")
def daily_record_add(request):
    """新增每日记录视图"""
    from django.http import JsonResponse
    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    if request.method == 'POST':
        # 手动处理表单数据
        department = (request.POST.get('department') or '').strip()
        work_content = (request.POST.get('work_content') or '').strip()
        status = request.POST.get('status') or daily_status.STATUS_TODO
        progress_raw = request.POST.get('progress', '0') or '0'
        due_date_raw = (request.POST.get('due_date') or '').strip()
        project_name = (request.POST.get('project_name') or '').strip()[:100]
        sync_followup = request.POST.get('project_sync_followup') == 'on'
        subtask_rows = _subtasks_from_post(request)

        # 校验
        errors = {}
        if not department:
            errors['department'] = '请填写提出部门'
        if not work_content:
            errors['work_content'] = '请填写工作内容'
        try:
            progress = int(progress_raw)
            if progress < 0 or progress > 100:
                errors['progress'] = '工作进度必须在 0-100 之间'
        except (TypeError, ValueError):
            errors['progress'] = '工作进度必须为数字'
            progress = 0
        if status not in daily_status.STATUS_VALUES:
            errors['status'] = '工作状态非法'
        # 截至日期：选填，格式 YYYY-MM-DD
        due_date = None
        if due_date_raw:
            try:
                due_date = datetime.strptime(due_date_raw, '%Y-%m-%d').date()
            except ValueError:
                errors['due_date'] = '截至日期格式不正确'

        if errors:
            if is_ajax:
                from django.template.loader import render_to_string
                html = render_to_string('records/daily_record_form_modal.html', {
                    'record': None,
                    'now': timezone.now(),
                    'errors': errors,
                    'form_data': {'department': department, 'work_content': work_content, 'status': status, 'progress': progress_raw, 'due_date': due_date_raw, 'project_name': project_name, 'sync_followup': sync_followup},
                    'subtasks': subtask_rows, 'sync_followup': sync_followup,
                    **_daily_form_extras(request),
                }, request=request)
                return JsonResponse({'ok': False, 'html': html}, status=422)
            # 独立页非 AJAX 回退：把用户输入与当前时间带回去，否则校验失败会清空整张表单
            return render(request, 'records/daily_record_form.html', {
                'now': timezone.now(),
                'errors': errors,
                'form_data': {'department': department, 'work_content': work_content, 'status': status, 'progress': progress_raw, 'due_date': due_date_raw, 'project_name': project_name, 'sync_followup': sync_followup},
                'subtasks': subtask_rows, 'sync_followup': sync_followup,
                **_daily_form_extras(request),
            })

        # 创建并保存记录（归属绑定当前用户，服务端强制，忽略前端提交的归属字段）
        with transaction.atomic():
            record = DailyRecord.objects.create(
                user=request.user,
                department=department,
                work_content=work_content,
                due_date=due_date,
                status=status,
                progress=progress,
                project_name=project_name,
            )
            _sync_subtasks_from_form(request, record)
            _sync_project_followup(request, record, sync_followup)
        log_operation(request, '每日记录', '新增', '[每日记录]下的新记录',
                      f'新增每日记录: {work_content}', after=snapshot(record))
        # 知识库沉淀（批次 3）：表单两问（要不要沉淀/给谁看）；失败只记日志不影响主流程
        from records import kb_sync as kb_service
        kb_service.apply_flag(
            record,
            enabled=request.POST.get('kb_enabled') == 'on',
            visibility=request.POST.get('kb_visibility') or 'private',
            actor=request.user, request=request)
        # 通知触发：保存为「未完成」时提醒本人（同记录幂等，编辑改回未完成不会重复提醒）
        if status == '未完成':
            try:
                from notifications.services import emit
                emit('daily_record_incomplete', recipient=request.user,
                     context={'record_date': timezone.now(), 'today': timezone.localdate(),
                              'progress': progress, 'work_content': work_content[:50]},
                     dedup_context=f'incomplete-new:{request.user.pk}:{timezone.localdate()}',
                     link='/daily_record/')
            except Exception:
                # 通知失败不影响业务主流程，但必须留痕以便事后排查
                logger.exception("每日记录新增后触发「未完成」通知失败")
        if is_ajax:
            return JsonResponse({'ok': True, 'message': '新增成功'})
        return redirect('home')
    if is_ajax:
        from django.template.loader import render_to_string
        html = render_to_string('records/daily_record_form_modal.html', {
            'record': None,
            'now': timezone.now(),
            'errors': {},
            'form_data': {},
            'subtasks': [],
            'sync_followup': True,
            **_daily_form_extras(request),
        }, request=request)
        return JsonResponse({'ok': True, 'html': html})
    # 独立新增页：日期及时间由模板显示系统当前时间，需显式传入
    return render(request, 'records/daily_record_form.html', {
        'now': timezone.now(), 'subtasks': [], 'sync_followup': True,
        **_daily_form_extras(request),
    })

def _daily_record_list_context(request):
    """列表页额外上下文：筛选下拉选项 + 顶部四张统计卡（全量口径）。"""
    return {
        'status_choices': daily_status.STATUS_CHOICES,
        'dr_kpi': record_stats.daily_record_kpi(request.user),
    }


daily_record_list = make_list_view(
    perm_module='daily_record', template_name='records/daily_record_list.html',
    page_var='records',
    queryset=lambda request: _my_daily_records(request.user).order_by('-record_date')
        .annotate(subtask_count=Count('subtasks', distinct=True),
                  followup_count=Count('followups', distinct=True)),
    search_fields=['work_content', 'department', 'project_name'],
    filters=[('department', 'department'), ('status', 'status')],
    option_queries={'departments': ('department', lambda request: _my_daily_records(request.user))},
    extra_context=_daily_record_list_context,
    # 纯 queryset 视图（model=None）需显式声明排序白名单；默认仍按日期倒序
    sortable=['record_date', 'due_date', 'status', 'progress'],
)


# 看板/日历一次最多取这么多行：超过就只渲染最近的一批，页面上标注总数，
# 避免有人攒了几千条记录时，一切到看板就把整表单数据打到浏览器。
DAILY_BOARD_LIMIT = 1000


@perm_required("daily_record", "read")
def daily_record_board_data(request):
    """看板/日历的全量数据源。

    列表页只服务端渲染当前页（默认 10 条），客户端没法据此复原「进行中 9 条」
    这类跨页数字，所以看板会显示 0。这里按同一套搜索/筛选条件返回全部记录，
    只带展示需要的字段——不是模型序列化，避免把无关字段（含用户外键）吐出去。

    口径与列表页一致：只看当前用户，筛选参数同名同义（search / department /
    status），分页与排序不影响结果。
    """
    qs = _my_daily_records(request.user).order_by('-record_date').annotate(
        subtask_count=Count('subtasks', distinct=True),
        followup_count=Count('followups', distinct=True))

    search_term = request.GET.get('search', '')
    if search_term:
        qs = qs.filter(Q(work_content__icontains=search_term)
                       | Q(department__icontains=search_term))
    department = request.GET.get('department', '')
    if department:
        qs = qs.filter(department=department)
    status = request.GET.get('status', '')
    if status:
        qs = qs.filter(status=status)

    total = qs.count()
    today = timezone.localdate()
    items = []
    for record in qs[:DAILY_BOARD_LIMIT]:
        local_dt = timezone.localtime(record.record_date)
        items.append({
            'id': record.id,
            'status': record.status,
            'tone': daily_status.tone(record.status),
            'progress': record.progress,
            'department': record.department or '',
            'projectName': record.project_name or '',
            'subtaskCount': record.subtask_count,
            'followupCount': record.followup_count,
            'content': (record.work_content or '')[:120],
            'date': local_dt.strftime('%Y-%m-%d'),
            'time': local_dt.strftime('%H:%M'),
            'due': record.due_date.strftime('%Y-%m-%d') if record.due_date else '',
            'dueNote': (record.due_date - today).days if record.due_date else None,
            'href': reverse('daily_record_detail', args=[record.id]),
            'actionUrl': reverse('daily_record_board_action', args=[record.id]),
        })

    return JsonResponse({
        'ok': True,
        'total': total,
        'truncated': total > DAILY_BOARD_LIMIT,
        'items': items,
    })

@perm_required("daily_record", "update")
def daily_record_edit(request, pk):
    """编辑每日记录视图"""
    from django.http import JsonResponse
    record = _get_my_record(request, pk)
    # 完成态是终点：状态/进度不可回退，子任务不可再增删改。
    # 其余字段（工作内容、部门、截至日期、知识库范围）仍允许修正。
    record_locked = record.status == daily_status.STATUS_DONE
    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    if request.method == 'POST':
        department = (request.POST.get('department') or '').strip()
        work_content = (request.POST.get('work_content') or '').strip()
        status = request.POST.get('status') or daily_status.STATUS_TODO
        progress_raw = request.POST.get('progress', '0') or '0'
        due_date_raw = (request.POST.get('due_date') or '').strip()
        project_name = (request.POST.get('project_name') or '').strip()[:100]
        sync_followup = request.POST.get('project_sync_followup') == 'on'
        if record_locked:
            # 完成态忽略前端提交的状态、进度与子任务行，只保留原值用于回显。
            status = daily_status.STATUS_DONE
            progress_raw = '100'
            project_name = record.project_name
            sync_followup = False
            subtask_rows = _form_subtask_rows(record)
        else:
            subtask_rows = _subtasks_from_post(request)

        errors = {}
        if not department:
            errors['department'] = '请填写提出部门'
        if not work_content:
            errors['work_content'] = '请填写工作内容'
        try:
            progress = int(progress_raw)
            if progress < 0 or progress > 100:
                errors['progress'] = '工作进度必须在 0-100 之间'
        except (TypeError, ValueError):
            errors['progress'] = '工作进度必须为数字'
            progress = record.progress
        if status not in daily_status.STATUS_VALUES:
            errors['status'] = '工作状态非法'
        # 截至日期：选填，格式 YYYY-MM-DD（留空表示清除）
        due_date = None
        if due_date_raw:
            try:
                due_date = datetime.strptime(due_date_raw, '%Y-%m-%d').date()
            except ValueError:
                errors['due_date'] = '截至日期格式不正确'

        if errors:
            if is_ajax:
                # 写回用户输入的值（不持久化），重渲染局部模板
                record.department = department
                record.work_content = work_content
                record.status = status
                if 'due_date' not in errors:
                    record.due_date = due_date
                from django.template.loader import render_to_string
                record.project_name = project_name
                html = render_to_string('records/daily_record_form_modal.html', {
                    'record': record,
                    'errors': errors,
                    'subtasks': subtask_rows,
                    'sync_followup': sync_followup,
                    **_daily_form_extras(request),
                }, request=request)
                return JsonResponse({'ok': False, 'html': html}, status=422)
            return render(request, 'records/daily_record_form.html', {
                'record': record, 'errors': errors,
                'subtasks': subtask_rows, 'sync_followup': sync_followup,
                **_daily_form_extras(request),
            })

        # 写入
        before_snap = snapshot(record)
        with transaction.atomic():
            record.department = department
            record.work_content = work_content
            record.status = status
            record.progress = progress
            record.due_date = due_date
            record.project_name = project_name
            record.save()
            if not record_locked:
                _sync_subtasks_from_form(request, record)
            _sync_project_followup(request, record, sync_followup)
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      f'编辑每日记录: {record.work_content}',
                      before=before_snap, after=snapshot(record))
        # 知识库沉淀（批次 3）：开关/范围有变化时同步；失败只记日志不影响主流程
        from records import kb_sync as kb_service
        kb_service.apply_flag(
            record,
            enabled=request.POST.get('kb_enabled') == 'on',
            visibility=request.POST.get('kb_visibility') or 'private',
            actor=request.user, request=request)
        if is_ajax:
            return JsonResponse({'ok': True, 'message': '保存成功'})
        return redirect('daily_record_list')
    if is_ajax:
        from django.template.loader import render_to_string
        html = render_to_string('records/daily_record_form_modal.html', {
            'record': record,
            'errors': {},
            'subtasks': _form_subtask_rows(record),
            'sync_followup': DailyFollowup.objects.filter(
                record=record, user=request.user, source='record').exists(),
            **_daily_form_extras(request),
        }, request=request)
        return JsonResponse({'ok': True, 'html': html})
    return render(request, 'records/daily_record_form.html', {
        'record': record,
        'subtasks': _form_subtask_rows(record),
        'sync_followup': DailyFollowup.objects.filter(
            record=record, user=request.user, source='record').exists(),
        **_daily_form_extras(request),
    })

@perm_required("daily_record", "read")
def daily_record_detail(request, pk):
    """每日记录详情视图"""
    record = _get_my_record(request, pk)
    context = {'record': record, **_daily_detail_context(record)}
    if _is_ajax(request):
        return _modal_detail(request, 'records/_daily_record_detail_modal.html', context)
    return render(request, 'records/daily_record_detail.html', context)


def _daily_redirect_back(request, fallback_url):
    """表单里的 next 只允许站内绝对路径，避免被借去做开放跳转。"""
    target = (request.POST.get('next') or '').strip()
    return redirect(target if target.startswith('/') and not target.startswith('//') else fallback_url)


def _my_subtask(request, record, pk):
    return get_object_or_404(DailySubtask, pk=pk, record=record, user=request.user)


@perm_required("daily_record", "update")
@require_POST
def daily_record_quick_complete(request, pk):
    """无子任务/跟进的简单事项：一键结束，状态与进度同时落位。"""
    record = _get_my_record(request, pk)
    if record.status != daily_status.STATUS_DONE or record.progress < 100:
        before = snapshot(record)
        record.status = daily_status.STATUS_DONE
        record.progress = 100
        record.save(update_fields=['status', 'progress'])
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      '标记完成', before=before, after=snapshot(record))
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


@perm_required("daily_record", "update")
@require_POST
def daily_record_quick_progress(request, pk):
    """详情页快捷标记进度：状态与进度同时落位，按五态默认值带出。

    只接受未完成的记录；完成态是终点，不能再回退或改进度。
    """
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)
    status = request.POST.get('status')
    if status not in daily_status.STATUS_VALUES or status == daily_status.STATUS_DONE:
        return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))
    progress = _progress_for_status(status, 0)
    if record.status != status or record.progress != progress:
        before = snapshot(record)
        record.status = status
        record.progress = progress
        record.save(update_fields=['status', 'progress'])
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      f'快捷标记进度: {status} {progress}%', before=before, after=snapshot(record))
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


def _locked_record_response(request):
    """完成态写入被拒绝：弹窗走 JSON，整页给 403，不留模糊的静默成功。"""
    message = '记录已完成，不能再修改进度、子任务或写跟进'
    if _is_ajax(request):
        return JsonResponse({'ok': False, 'message': message}, status=403)
    return HttpResponseForbidden(message)


@perm_required("daily_record", "update")
@require_POST
def daily_record_board_action(request, pk):
    """看板卡片的三个快捷动作，统一走一个 JSON 端点。

    - action=status：换状态，进度按四态默认值带出；
    - action=progress：只给百分比。0 回「未完成」、100 记「完成」、其余「进行中」，
      否则会留下「未完成 60%」这种自相矛盾的组合。与 action=status 同属
      「更新状态与进度」这一个图标，不再单独占一个入口；
    - action=subtask：追加一条子任务，状态继承记录当前状态，便于卡片上直接拆活；
    - action=followup：追加一条跟进，顺带记下当时的记录状态与进度，
      时间线上才看得出「这条跟进是在什么局面下写的」。

    完成态一律 403：完成是终点，进度、子任务、跟进都已锁定，看板不开口子。
    """
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)

    action = (request.POST.get('action') or '').strip()
    message = ''
    before = snapshot(record)

    if action == 'progress':
        pct = _clamp_progress(request.POST.get('progress'), record.progress)
        if pct <= 0:
            status = daily_status.STATUS_TODO
        elif pct >= 100:
            status = daily_status.STATUS_DONE
            pct = 100
        else:
            status = daily_status.STATUS_DOING
        if (record.status, record.progress) != (status, pct):
            record.status = status
            record.progress = pct
            record.save(update_fields=['status', 'progress'])
            message = f'进度更新为 {pct}%'

    elif action == 'status':
        status = request.POST.get('status')
        if status not in daily_status.STATUS_VALUES:
            return JsonResponse({'ok': False, 'message': '状态不存在'}, status=400)
        progress = _progress_for_status(status, 0)
        if (record.status, record.progress) != (status, progress):
            record.status = status
            record.progress = progress
            record.save(update_fields=['status', 'progress'])
            message = f'状态更新为 {status}'

    elif action == 'subtask':
        title = (request.POST.get('title') or '').strip()
        if not title:
            return JsonResponse({'ok': False, 'message': '子任务名称不能为空'}, status=400)
        status = record.status if record.status in (
            daily_status.STATUS_TODO, daily_status.STATUS_DOING, daily_status.STATUS_BLOCKED
        ) else daily_status.STATUS_TODO
        order = DailySubtask.objects.filter(record=record, user=request.user).count()
        subtask = DailySubtask.objects.create(
            user=request.user, record=record, title=title[:200], status=status,
            progress=_progress_for_status(status, 0), sort_order=order,
        )
        message = f'已添加子任务：{subtask.title}'
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      message, after=snapshot(subtask))

    elif action == 'followup':
        content = (request.POST.get('content') or '').strip()
        if not content:
            return JsonResponse({'ok': False, 'message': '跟进内容不能为空'}, status=400)
        followup = DailyFollowup.objects.create(
            user=request.user, record=record,
            content=content[:2000],
            status=record.status,
            progress=record.progress,
            source='manual',
        )
        message = '已记录跟进'
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      message, after=snapshot(followup))
    else:
        return JsonResponse({'ok': False, 'message': '未知操作'}, status=400)

    if action in ('progress', 'status'):
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      message, before=before, after=snapshot(record))

    return JsonResponse({
        'ok': True,
        'message': message,
        'status': record.status,
        'progress': record.progress,
        'subtaskCount': DailySubtask.objects.filter(record=record, user=request.user).count(),
        'followupCount': DailyFollowup.objects.filter(record=record, user=request.user).count(),
    })


@perm_required("daily_record", "update")
@require_POST
def daily_record_subtask_add(request, pk):
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)
    title = (request.POST.get('title') or '').strip()
    if title:
        parent_id = request.POST.get('parent') or ''
        parent = DailySubtask.objects.filter(
            pk=parent_id, record=record, user=request.user).first() if parent_id.isdigit() else None
        order = DailySubtask.objects.filter(record=record, user=request.user).count()
        status = request.POST.get('status') if request.POST.get('status') in daily_status.STATUS_VALUES else daily_status.STATUS_TODO
        subtask = DailySubtask.objects.create(
            user=request.user, record=record, title=title[:200], parent=parent,
            status=status,
            progress=_progress_for_status(status, request.POST.get('progress'), 0),
            sort_order=order,
        )
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      f'追加子任务: {subtask.title}', after=snapshot(subtask))
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


@perm_required("daily_record", "update")
@require_POST
def daily_record_subtask_edit(request, pk, subtask_pk):
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)
    subtask = _my_subtask(request, record, subtask_pk)
    title = (request.POST.get('title') or '').strip()
    if title:
        parent_id = request.POST.get('parent') or ''
        parent = None
        if parent_id.isdigit() and int(parent_id) != subtask.pk:
            parent = DailySubtask.objects.filter(
                pk=parent_id, record=record, user=request.user).first()
        before = snapshot(subtask)
        subtask.title = title[:200]
        subtask.status = request.POST.get('status') if request.POST.get('status') in daily_status.STATUS_VALUES else subtask.status
        subtask.progress = _progress_for_status(subtask.status, request.POST.get('progress'), subtask.progress)
        subtask.parent = parent
        subtask.save()
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      f'编辑子任务: {subtask.title}', before=before, after=snapshot(subtask))
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


@perm_required("daily_record", "update")
@require_POST
def daily_record_subtask_delete(request, pk, subtask_pk):
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)
    subtask = _my_subtask(request, record, subtask_pk)
    before = snapshot(subtask)
    title = subtask.title
    subtask.delete()
    log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                  f'删除子任务: {title}', before=before)
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


@perm_required("daily_record", "update")
@require_POST
def daily_record_followup_add(request, pk):
    record = _get_my_record(request, pk)
    if record.status == daily_status.STATUS_DONE:
        return _locked_record_response(request)
    content = (request.POST.get('content') or '').strip()
    if content:
        subtask_id = request.POST.get('subtask') or ''
        subtask = None
        if subtask_id.isdigit():
            subtask = DailySubtask.objects.filter(
                pk=subtask_id, record=record, user=request.user).first()
        raw_progress = (request.POST.get('progress') or '').strip()
        followup = DailyFollowup.objects.create(
            user=request.user, record=record, subtask=subtask,
            content=content[:2000],
            status=request.POST.get('status') if request.POST.get('status') in daily_status.STATUS_VALUES else '',
            progress=_clamp_progress(raw_progress, 0) if raw_progress else None,
            source='manual',
        )
        log_operation(request, '每日记录', '更新', f'[每日记录]下的记录#{record.id}',
                      '写跟进', after=snapshot(followup))
    return _daily_redirect_back(request, reverse('daily_record_detail', args=[pk]))


@perm_required("daily_record", "read")
def daily_record_incomplete(request):
    """首页「未完成记录 · 查看全部」：页内弹窗列出当前用户全部未完成记录。

    首页面板只渲染最紧急的 5 条，其余记录由本视图一次性补齐；排序与首页一致
    （截止日期升序、空值置后）。非 AJAX 访问回退到列表页的「未完成」筛选。
    """
    today = timezone.localdate()
    records = list(
        _my_daily_records(request.user)
        .filter(status='未完成')
        .order_by(F('due_date').asc(nulls_last=True), '-record_date')
    )
    for rec in records:
        if rec.due_date:
            rec.days_left = (rec.due_date - today).days
            rec.is_overdue = rec.days_left < 0
        else:
            rec.days_left = None
            rec.is_overdue = False
    if _is_ajax(request):
        html = render_to_string(
            'records/_incomplete_daily_records_items.html',
            {'records': records, 'total': len(records)},
            request=request,
        )
        return JsonResponse({'ok': True, 'html': html})
    return redirect(f"{reverse('daily_record_list')}?status=未完成")


@perm_required("daily_record", "create")
def daily_record_kb_sync_batch(request):
    """批量沉淀：当前用户全部未沉淀记录 → 知识库（一律私有，D5 拍板）。

    独立于单条表单开关：给「先记了、后来想归档」的人一个一次到位的入口。
    """
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'message': '仅支持 POST 请求'}, status=405)
    from records import kb_sync as kb_service
    ok, fail = kb_service.sync_batch(request.user, request=request)
    if ok or fail:
        log_operation(request, '每日记录', '批量沉淀', '[每日记录]下的批量沉淀',
                      f'批量沉淀每日记录到知识库：成功 {ok} 条，失败 {fail} 条')
    message = f'批量沉淀完成：成功 {ok} 条' + (f'，失败 {fail} 条' if fail else '，没有需要沉淀的记录')
    return JsonResponse({'ok': True, 'message': message, 'synced': ok, 'failed': fail})

def _daily_record_export_queryset(request):
    """导出取数：默认全部；带 ids 参数时只导出选中行（列表页批量导出，drl-3）。

    ids 始终叠加 _my_daily_records 的归属过滤，跨用户 id 无效。
    """
    qs = _my_daily_records(request.user).order_by('-record_date')
    raw = (request.GET.get('ids') or '').strip()
    if raw:
        ids = []
        for part in raw.split(','):
            part = part.strip()
            if part.isdigit():
                ids.append(int(part))
        if ids:
            qs = qs.filter(id__in=ids)
    return qs


daily_record_export = make_export_view(
    perm_module='daily_record', sheet_title='每日记录', log_label='每日记录',
    filename_base='每日记录', empty_text='当前无每日记录，无法导出Excel',
    queryset=_daily_record_export_queryset,
    headers=['序号', '日期及时间', '提出部门', '工作内容', '工作状态', '工作进度'],
    row_values=lambda obj, serial: [
        serial, obj.record_date.strftime('%Y-%m-%d %H:%M:%S'),
        obj.department, obj.work_content, obj.status, f'{obj.progress}%',
    ],
)


@require_POST
def daily_record_batch(request):
    """列表页批量操作：标记完成 / 删除（规划书 drl-3）。

    数据范围一律叠加 _my_daily_records（行级隔离），权限按动作分别校验：
    标记完成要 update，删除要 delete；逐动作留痕，before 只在单条时携带快照。
    """
    from accounts.services import has_perm

    action = request.POST.get('action', '')
    ids = []
    for part in (request.POST.get('ids') or '').split(','):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    if not ids:
        return JsonResponse({'ok': False, 'message': '未选择任何记录'}, status=400)

    if action == 'complete':
        if not has_perm(request.user, 'daily_record', 'update'):
            return JsonResponse({'ok': False, 'message': '没有执行该操作的权限'}, status=403)
        updated = (
            _my_daily_records(request.user)
            .filter(id__in=ids)
            .exclude(status='完成')
            .update(status='完成', progress=100)
        )
        log_operation(
            request, '每日记录', '批量完成', f'[每日记录]下的记录（选中 {len(ids)} 条）',
            f'批量标记完成：{updated} 条每日记录',
        )
        return JsonResponse({'ok': True, 'message': f'已标记完成 {updated} 条', 'updated': updated})

    if action == 'delete':
        if not has_perm(request.user, 'daily_record', 'delete'):
            return JsonResponse({'ok': False, 'message': '没有执行该操作的权限'}, status=403)
        objs = list(_my_daily_records(request.user).filter(id__in=ids))
        if not objs:
            return JsonResponse({'ok': False, 'message': '没有可删除的记录'}, status=404)
        before = snapshot(objs[0]) if len(objs) == 1 else None
        ids_str = ','.join(str(o.pk) for o in objs)
        _my_daily_records(request.user).filter(id__in=[o.pk for o in objs]).delete()
        log_operation(
            request, '每日记录', '批量删除', f'[每日记录]下的记录#{ids_str}',
            f'批量删除 {len(objs)} 条每日记录', before=before,
        )
        return JsonResponse({'ok': True, 'message': f'已删除 {len(objs)} 条', 'deleted': len(objs)})

    return JsonResponse({'ok': False, 'message': '未知的操作类型'}, status=400)


# 删除功能视图（工厂统一实现：仅 POST + 权限校验 + 操作留痕）
decoration_delete = make_delete_view(
    model=Decoration, perm_module='decoration', label='装修',
    display_field='project_name', redirect_name='decoration_list',
)

customer_credit_delete = make_delete_view(
    model=CustomerCredit, perm_module='customer_credit', label='客户账期',
    display_field='customer_name', redirect_name='customer_credit_list',
    after_delete=lambda obj, obj_id: attachment_services.delete_for_object(obj, obj_id),
)

customer_complaint_delete = make_delete_view(
    model=CustomerComplaint, perm_module='customer_complaint', label='客户客诉',
    display_field='customer_name', redirect_name='customer_complaint_list',
    after_delete=lambda obj, obj_id: attachment_services.delete_for_object(obj, obj_id),
)

regulation_delete = make_delete_view(
    model=Regulation, perm_module='regulation', label='制度及处罚',
    display_field='title', redirect_name='regulation_list',
)

price_evaluation_delete = make_delete_view(
    model=PriceEvaluation, perm_module='price_evaluation', label='核价',
    display_field='project_category', redirect_name='price_evaluation_list',
)

daily_record_delete = make_delete_view(
    perm_module='daily_record', label='每日记录',
    display_field='work_content', redirect_name='daily_record_list',
    getter=_get_my_record,
)


# 保险视图
def _filter_insurance_expired(qs, value):
    """保险到期状态筛选：expired=已到期，not_expired=未到期（与原实现一致）。"""
    today = timezone.localdate()
    if value == 'expired':
        return qs.filter(end_date__lt=today)
    if value == 'not_expired':
        return qs.filter(end_date__gte=today)
    return qs


insurance_list = make_list_view(
    perm_module='insurance', template_name='records/insurance_list.html',
    page_var='insurances', model=Insurance,
    search_fields=['company_name', 'title', 'order_number', 'department', 'remarks'],
    filters=[
        ('company_name', 'company_name__icontains'),
        ('title', 'title__icontains'),
        ('department', 'department'),
        ('is_expired', _filter_insurance_expired),
        ('date_start', 'end_date__gte', None, 'date_start'),
        ('date_end', 'end_date__lte', None, 'date_end'),
    ],
    filter_options={'departments': 'department'},
    row_hook=_inject_attachment_counts,
)

insurance_add, insurance_edit = make_form_view(
    model=Insurance, form_class=InsuranceForm, perm_module='insurance',
    log_label='保险', display_field='company_name',
    redirect_name='insurance_list', template_name='records/insurance_form.html',
    title_add='新增保险', title_edit='编辑保险',
    after_save=lambda obj, created: insurance_services.attach_record_safe(obj),
)

def _delete_insurance_files(obj, obj_id):
    """保险删除后清理：通用附件（按删除前的 obj_id）+ 原属保单年度重算。"""
    attachment_services.delete_for_object(obj, obj_id)
    insurance_services.detach_record(obj)


insurance_delete = make_delete_view(
    model=Insurance, perm_module='insurance', label='保险',
    display_field='company_name', redirect_name='insurance_list',
    after_delete=_delete_insurance_files,
)

insurance_export = make_export_view(
    model=Insurance, perm_module='insurance', sheet_title='保险记录', log_label='保险',
    filename_base='保险记录', empty_text='当前无保险记录，无法导出Excel',
    headers=['序号', '公司名称', '标题', '单号', '保费', '签发日期', '截止日期', '是否已经到期', '部门', '备注'],
    row_values=lambda obj, serial: [
        serial, obj.company_name, obj.title, obj.order_number or '',
        obj.premium, obj.issue_date.strftime('%Y-%m-%d'), obj.end_date.strftime('%Y-%m-%d'),
        obj.expired_days, obj.department, obj.remarks or '',
    ],
)


# 金属价格详情视图
@perm_required("metal_price", "read")
def metal_price_detail(request, metal_name):
    """金属价格详情视图 - 优化数据库查询"""

    def _attach_change_pct(price_obj):
        """给行情行补一个涨跌幅（相对上一采集日）。

        price_change 存的是「今价 - 昨价」的绝对值，分母还原成昨价再算百分比；
        昨价为 0（首条数据）时不给涨幅，模板侧隐藏该字段而不是显示除零垃圾。
        """
        try:
            prev = float(price_obj.price) - float(price_obj.price_change)
            price_obj.change_pct = (
                round(float(price_obj.price_change) / prev * 100, 2) if prev else None
            )
        except (TypeError, ValueError):
            price_obj.change_pct = None

    # 获取所有金属名称列表（去重）
    all_metals = sorted(list(set(MetalPrice.objects.values_list('metal_name', flat=True))))

    # 切换条分两组：真实抓取的行情在前，抓不到才兜底的【演示】数据在后
    # （库里的前缀是全角【演示】，不能只按半角 [演示] 匹配）
    live_metals = [m for m in all_metals if '演示' not in m]
    demo_metals = [m for m in all_metals if '演示' in m]

    # 优化：一次性获取当前金属的所有相关数据
    metal_prices = MetalPrice.objects.filter(metal_name=metal_name).order_by('-crawl_date')

    # 获取当前金属的最新价格
    latest_price = metal_prices.first()
    if latest_price:
        _attach_change_pct(latest_price)

    # 获取该金属的历史价格（最近30天）
    price_history = list(metal_prices[:30])
    for _p in price_history:
        _attach_change_pct(_p)

    # 图表数据使用相同的数据集，避免重复查询
    chart_labels = []
    chart_data = []

    # 修复：反转数据以正确的时间顺序显示图表
    for price in reversed(price_history):
        chart_labels.append(price.crawl_date.strftime('%m-%d'))
        chart_data.append(float(price.price))

    # 徽标/标题用的短名：去掉【演示】/[演示] 前缀，如 "【演示】电解铜" -> "电解铜"
    current_metal_short = (
        metal_name.replace('【演示】', '').replace('[演示]', '').strip()
    )

    context = {
        'current_metal': metal_name,
        'current_metal_short': current_metal_short,
        'live_metals': live_metals,
        'demo_metals': demo_metals,
        'all_metals': all_metals,
        'latest_price': latest_price,
        'price_history': price_history,
        'chart_labels': chart_labels,
        'chart_data': chart_data,
    }
    if _is_ajax(request):
        return _modal_detail(request, 'records/_metal_price_detail_modal.html', context)
    return render(request, 'records/metal_price_detail.html', context)


@require_POST
@perm_required("metal_price", "update")
def refresh_metal_prices(request):
    """刷新金属价格数据（仅 POST）。

    审查 P1-45：原先只有 ``@perm_required``，GET 也能触发一次真实的外部抓取
    并写库——浏览器预取、邮件扫描器、甚至页面里一个 <img src> 都能让有权限的
    账号被动发起写操作。刷新是「改变服务端状态」的动作，必须是 POST。
    错误信息同样不再回显 ``str(e)``（异常文本可能含上游 URL/证书细节），
    详细原因只进操作日志。
    """
    from .metal_price_service import fetch_and_save_prices

    try:
        saved_prices = fetch_and_save_prices(use_sample=False)

        if saved_prices:
            metals = '、'.join([p.metal_name for p in saved_prices])
            log_operation(request, '金属价格', '更新', '[金属价格]下的价格刷新',
                          f'刷新金属价格: {metals}（共{len(saved_prices)}种）')
            return JsonResponse({
                'success': True,
                'message': f'成功更新 {len(saved_prices)} 种金属价格',
                'count': len(saved_prices)
            })
        else:
            log_operation(request, '金属价格', '更新', '[金属价格]下的价格刷新', '刷新金属价格: 未能获取到数据')
            return JsonResponse({
                'success': False,
                'message': '未能获取到金属价格数据'
            })
    except Exception as e:
        log_operation(request, '金属价格', '更新', '[金属价格]下的价格刷新', f'刷新金属价格出错: {e}')
        return JsonResponse({
            'success': False,
            'message': '更新价格时出错，请稍后重试或查看操作日志'
        })




@perm_required("data_view", "read")
def data_download(request):
    """数据下载页面视图"""
    # 统计各模块数据数量
    decoration_count = Decoration.objects.count()
    customer_credit_count = CustomerCredit.objects.count()
    customer_complaint_count = CustomerComplaint.objects.count()
    complaint_count = Complaint.objects.count()
    regulation_count = Regulation.objects.count()
    price_evaluation_count = PriceEvaluation.objects.count()
    insurance_count = Insurance.objects.count()
    daily_record_count = _my_daily_records(request.user).count()
    
    context = {
        'decoration_count': decoration_count,
        'customer_credit_count': customer_credit_count,
        'customer_complaint_count': customer_complaint_count,
        'complaint_count': complaint_count,
        'regulation_count': regulation_count,
        'price_evaluation_count': price_evaluation_count,
        'insurance_count': insurance_count,
        'daily_record_count': daily_record_count,
    }
    
    return render(request, 'records/data_download.html', context)


# 客诉视图
complaint_list = make_list_view(
    perm_module='complaint', template_name='records/complaint_list.html',
    page_var='complaints', model=Complaint,
    search_fields=['dispute_type', 'defendant', 'case_number', 'court', 'lawyer', 'progress', 'detailed_progress', 'remarks'],
    filters=[
        ('dispute_type', 'dispute_type'),
        ('defendant', 'defendant__icontains'),
        ('case_number', 'case_number'),
        ('court', 'court'),
        ('lawyer', 'lawyer'),
        ('progress', 'progress'),
    ],
    filter_options={'dispute_types': 'dispute_type', 'courts': 'court', 'lawyers': 'lawyer'},
    extra_context={'progress_choices': [('立案', '立案'), ('审理中', '审理中'), ('判决', '判决'), ('执行', '执行'), ('结案', '结案')]},
    row_hook=_inject_attachment_counts,
)

# 诉讼留痕模块名为「诉讼」，页面标题为「客诉」（与原实现一致）
complaint_add, complaint_edit = make_form_view(
    model=Complaint, form_class=ComplaintForm, perm_module='complaint',
    log_label='诉讼', display_field='case_number',
    redirect_name='complaint_list', template_name='records/complaint_form.html',
    title_add='新增客诉', title_edit='编辑客诉',
)

complaint_delete = make_delete_view(
    model=Complaint, perm_module='complaint', label='客诉',
    display_field='case_number', redirect_name='complaint_list',
    after_delete=lambda obj, obj_id: attachment_services.delete_for_object(obj, obj_id),
)

complaint_export = make_export_view(
    model=Complaint, perm_module='complaint', sheet_title='客诉记录', log_label='诉讼',
    filename_base='客诉记录', empty_text='当前无客诉记录，无法导出Excel',
    headers=complaint_io.COMPLAINT_HEADERS,
    row_values=complaint_io.complaint_export_row,
)


@perm_required("complaint", "create")
def complaint_import(request):
    """导入第 1/2 步：上传 Excel → 预览（新增/更新/跳过/错误）。"""
    if request.method != 'POST':
        return render(request, 'records/complaint_import.html')

    upload = request.FILES.get('file')
    overwrite = request.POST.get('overwrite') == '1'
    if not upload:
        return render(request, 'records/complaint_import.html', {
            'error': '请选择要导入的 Excel 文件',
        })
    try:
        raw_headers, rows = complaint_io.parse_excel_with_headers(upload)
        if not rows:
            raise ValueError('Excel 中没有可导入的数据行')
        preview = complaint_io.build_preview(rows, overwrite=overwrite)
        header_report = complaint_io.build_header_report(raw_headers)
    except ValueError as exc:
        return render(request, 'records/complaint_import.html', {
            'error': str(exc),
        })
    payload = json.dumps(rows, ensure_ascii=False)
    if len(payload.encode('utf-8')) > 2 * 1024 * 1024:
        return render(request, 'records/complaint_import.html', {
            'error': '文件内容过大，无法一次性预览；请拆分为多个 Excel 分批导入。',
        })
    return render(request, 'records/complaint_import_preview.html', {
        'preview': preview,
        'header_report': header_report,
        'payload': payload,
        'overwrite': overwrite,
        'filename': upload.name,
    })


@perm_required("complaint", "create")
@require_POST
def complaint_import_confirm(request):
    """导入第 3 步：确认写入（单事务全成全败）。"""
    try:
        rows = json.loads(request.POST.get('payload') or '[]')
        if not isinstance(rows, list) or not rows:
            raise ValueError('导入数据已失效，请重新上传文件')
        overwrite = request.POST.get('overwrite') == '1'
        preview = complaint_io.build_preview(rows, overwrite=overwrite)
        if preview['errors']:
            raise ValueError('导入数据校验未通过：' + '；'.join(preview['errors'][:10]))
        if preview['summary']['update'] and not has_perm(
            request.user, 'complaint', 'update'
        ):
            raise ValueError('当前账号缺少编辑权限，无法更新已有记录')
        result = complaint_io.apply_rows(rows, overwrite=overwrite)
    except (ValueError, json.JSONDecodeError) as exc:
        return render(request, 'records/complaint_import.html', {
            'error': str(exc),
        })

    log_operation(
        request, '诉讼', '导入', '[诉讼]下的导入',
        f'导入诉讼记录: 新增{result["created"]} 更新{result["updated"]} 跳过{result["skipped"]}',
    )
    return render(request, 'records/complaint_import_result.html', {'result': result})


@perm_required("complaint", "read")
def complaint_template(request):
    """下载导入模板：16 列表头 + 填写说明。"""
    return complaint_io.template_response()


@perm_required("complaint", "read")
def complaint_weekly_pdf(request):
    """导出诉讼案件周报 PDF：剔除已结案，货款纠纷在上、非货款纠纷另起一页。

    ?week=last 取上一周（供每周一自动任务）；?start=&end= 指定任意窗口；
    ?html=1 返回自包含打印页，用于核对版式或由浏览器另存为 PDF。
    """
    try:
        context = complaint_weekly.build_context(
            week=request.GET.get('week', 'current'),
            start=request.GET.get('start') or None,
            end=request.GET.get('end') or None,
        )
    except (ValueError, TypeError) as exc:
        return HttpResponseBadRequest(f'周报日期参数无效：{exc}')

    html = complaint_weekly.render_html(context)
    if request.GET.get('html') == '1':
        return HttpResponse(html)

    try:
        pdf_bytes = complaint_weekly.render_pdf(html, context['generated_at'])
    except Exception as exc:
        logger.exception('诉讼案件周报 PDF 生成失败')
        return HttpResponse(f'PDF 生成失败（{type(exc).__name__}），请查看服务日志。', status=500)

    window = context['window']
    filename = '诉讼案件周报-%s-%s.pdf' % (
        window.label_start.strftime('%Y%m%d'), window.label_end.strftime('%Y%m%d'),
    )
    from work_record.export_utils import content_disposition

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = content_disposition(
        filename, ascii_fallback='complaint-weekly.pdf'
    )
    # 导出动作本身写留痕，周窗口统计按 operation_type='导出' 排除，不污染本周更新内容
    log_operation(
        request, '诉讼', '导出', '[诉讼]下的导出',
        f'导出诉讼案件周报PDF: {context["open_count"]} 条',
    )
    return response


# ---- 诉讼周报：先预览并编辑，确认后再下载 ----
# 明细中允许编辑的展示字段（均为渲染后的字符串，覆盖仅作用于本次导出，不写回数据库）
_WEEKLY_ROW_FIELDS = (
    ('case_number', '案号'), ('plaintiff', '原告'), ('defendant', '被告'),
    ('dispute_type', '纠纷类型'), ('amount', '涉案金额'), ('progress', '进度'),
    ('court', '受理法院'), ('lawyer', '代理律师'), ('detailed_progress', '详细进度'),
)


def _weekly_context_from(data):
    """统一解析窗口参数并组装上下文；返回 (context, 错误响应或 None)。"""
    try:
        week = data.get('week') or 'current'
        if week not in ('current', 'last'):
            week = 'current'  # 自定义日期由 start/end 决定，week 仅作兜底
        context = complaint_weekly.build_context(
            week=week,
            start=data.get('start') or None,
            end=data.get('end') or None,
        )
    except (ValueError, TypeError) as exc:
        return None, HttpResponseBadRequest(f'周报日期参数无效：{exc}')
    return context, None


def _weekly_apply_edits(context, data):
    """把表单中的编辑覆盖到上下文（仅本次导出，不写回数据库）。"""
    title = (data.get('title') or '').strip()
    if title:
        context['title'] = title
    if 'updates_text' in data:
        context['updates'] = [
            line.strip() for line in data.get('updates_text', '').splitlines() if line.strip()
        ]
    for gi, group in enumerate(context['groups']):
        for row in group['rows']:
            prefix = f'row_{gi}_{row["seq"]}_'
            for field, _label in _WEEKLY_ROW_FIELDS:
                key = prefix + field
                if key in data:
                    row[field] = data.get(key)
            note_key = prefix + 'note_lines'
            if note_key in data:
                row['note_lines'] = [
                    line.strip() for line in data.get(note_key, '').splitlines() if line.strip()
                ] or ['—']


def _weekly_pdf_response(request, context):
    """把上下文渲染为 PDF 下载响应，并写导出留痕。"""
    html = complaint_weekly.render_html(context)
    try:
        pdf_bytes = complaint_weekly.render_pdf(html, context['generated_at'])
    except Exception as exc:
        logger.exception('诉讼案件周报 PDF 生成失败')
        return HttpResponse(f'PDF 生成失败（{type(exc).__name__}），请查看服务日志。', status=500)
    window = context['window']
    filename = '诉讼案件周报-%s-%s.pdf' % (
        window.label_start.strftime('%Y%m%d'), window.label_end.strftime('%Y%m%d'),
    )
    from work_record.export_utils import content_disposition

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = content_disposition(
        filename, ascii_fallback='complaint-weekly.pdf'
    )
    log_operation(
        request, '诉讼', '导出', '[诉讼]下的导出',
        f'导出诉讼案件周报PDF: {context["open_count"]} 条',
    )
    return response


@perm_required("complaint", "read")
def complaint_weekly_pdf_preview(request):
    """诉讼周报：先预览并编辑，确认后再下载 PDF。"""
    if request.method == 'POST':
        context, err = _weekly_context_from(request.POST)
        if err:
            return err
        _weekly_apply_edits(context, request.POST)
        return _weekly_pdf_response(request, context)

    context, err = _weekly_context_from(request.GET)
    if err:
        return err
    edit_groups = []
    for gi, group in enumerate(context['groups']):
        edit_rows = []
        for row in group['rows']:
            prefix = f'row_{gi}_{row["seq"]}_'
            fields = [
                {'name': field, 'label': label, 'value': row.get(field) or ''}
                for field, label in _WEEKLY_ROW_FIELDS
            ]
            edit_rows.append({
                'prefix': prefix,
                'row': row,
                'fields': fields,
                'note_text': '\n'.join(row['note_lines']) if row['note_lines'] != ['—'] else '',
            })
        edit_groups.append({'heading': group['heading'], 'rows': edit_rows})
    return render(request, 'records/complaint_weekly_preview.html', {
        'preview_html': complaint_weekly.render_html(context),
        'title': context['title'],
        'updates_text': '\n'.join(context['updates']),
        'window_label': context['window'].label,
        'week': request.GET.get('week', 'current') or 'current',
        'start': request.GET.get('start', ''),
        'end': request.GET.get('end', ''),
        'edit_groups': edit_groups,
        'open_count': context['open_count'],
    })


@perm_required("complaint", "read")
@require_POST
def complaint_weekly_pdf_preview_html(request):
    """AJAX：按编辑后的内容重新渲染打印页，供预览 iframe 实时刷新。"""
    context, err = _weekly_context_from(request.POST)
    if err:
        return err
    _weekly_apply_edits(context, request.POST)
    return HttpResponse(complaint_weekly.render_html(context))


@perm_required("decoration", "read")
def decoration_detail(request, pk):
    """装修记录详情视图"""
    decoration = get_object_or_404(Decoration, pk=pk)
    if _is_ajax(request):
        return _modal_detail(request, 'records/_decoration_detail_modal.html', {'decoration': decoration})
    return render(request, 'records/decoration_detail.html', {'decoration': decoration})


def _ensure_credit_docs(credit):
    """前期资料 6 项 get_or_create：详情页总是有完整的清单可填（含历史单）。"""
    existing = set(credit.docs.values_list('doc_type', flat=True))
    for doc_type, _label in CustomerCreditDoc.DOC_TYPES:
        if doc_type not in existing:
            CustomerCreditDoc.objects.create(credit=credit, doc_type=doc_type)


@perm_required("customer_credit", "read")
def customer_credit_detail(request, pk):
    """客户账期详情视图（已取消 AJAX 弹窗，一律整页渲染）。

    详情承载前期资料清单、关联评审、批准账期等区块，精简弹窗无法呈现这些
    内容；列表「详细」与行点击都走整页，避免同一入口出现两套信息量不同的详情。
    """
    credit = get_object_or_404(CustomerCredit, pk=pk)
    linked_reviews = credit.reviews.order_by('-id')
    _ensure_credit_docs(credit)
    docs = list(credit.docs.all())
    return render(request, 'records/customer_credit_detail.html', {
        'credit': credit,
        'linked_reviews': linked_reviews,
        'docs': docs,
        'provided_doc_count': sum(1 for d in docs if d.status == '已收集'),
        **attachment_services.panel_context(request, credit),
    })


@perm_required('customer_credit', 'update')
def customer_credit_docs_save(request, pk):
    """保存前期资料清单：状态 / 收集日期 / 备注 / 附件，整块一次提交。"""
    credit = get_object_or_404(CustomerCredit, pk=pk)
    if request.method != 'POST':
        return redirect('customer_credit_detail', pk=pk)

    from django.utils.dateparse import parse_date

    for doc in credit.docs.all():
        prefix = f'doc_{doc.id}_'
        status = request.POST.get(prefix + 'status')
        if status not in dict(CustomerCreditDoc.STATUS):
            continue
        doc.status = status
        doc.note = (request.POST.get(prefix + 'note') or '')[:300]
        collected = parse_date(request.POST.get(prefix + 'date') or '')
        # 只有「已提供」才保留收集日期；待处理 / 不适用 一律清空，与前端联动一致
        doc.collected_date = collected if status == '已收集' else None
        upload = request.FILES.get(prefix + 'file')
        if upload:
            if doc.attachment:
                doc.attachment.delete(save=False)
            doc.attachment = upload
        doc.save()

    for doc_id in request.POST.getlist('remove_file'):
        try:
            doc = credit.docs.get(pk=int(doc_id))
        except (ValueError, CustomerCreditDoc.DoesNotExist):
            continue
        if doc.attachment:
            doc.attachment.delete(save=False)
            doc.attachment = None
            doc.save(update_fields=['attachment'])

    log_operation(request, '客户账期', '更新', f'[客户账期]下的记录#{credit.id}',
                  f'更新前期资料: {credit.customer_name}', after=snapshot(credit))
    messages.success(request, '前期资料已保存')
    return redirect('customer_credit_detail', pk=pk)


@perm_required("complaint", "read")
def complaint_detail(request, pk):
    """诉讼详情视图（已取消 AJAX 弹窗，一律整页渲染）"""
    complaint = get_object_or_404(Complaint, pk=pk)
    context = {
        'complaint': complaint,
        **attachment_services.panel_context(request, complaint),
    }
    return render(request, 'records/complaint_detail.html', context)


@perm_required("complaint", "update")
@require_POST
def complaint_advance(request, pk):
    """诉讼状态推进：更新 progress 并自动回填对应状态的日期字段（仅当该日期为空时）。

    状态推进遵守 OperationLog 统一留痕约束；日期字段一旦写入不被覆盖，保留首次
    进入该状态的时间。
    """
    complaint = get_object_or_404(Complaint, pk=pk)
    new_progress = request.POST.get('progress', '').strip()
    valid = {c[0] for c in Complaint.PROGRESS_CHOICES}
    if new_progress not in valid:
        return HttpResponseBadRequest('非法的诉讼状态')

    before_snap = snapshot(complaint)
    complaint.progress = new_progress
    # 自动回填当前状态对应的日期字段（仅首次进入时）
    date_field = Complaint.PROGRESS_DATE_FIELD.get(new_progress)
    if date_field and not getattr(complaint, date_field):
        setattr(complaint, date_field, timezone.localdate())
    complaint.save()
    log_operation(
        request, '诉讼', '状态变更', f'[诉讼]下的记录#{complaint.id}',
        f'诉讼状态推进: {complaint.case_number} → {new_progress}',
        before=before_snap, after=snapshot(complaint),
    )
    return redirect('complaint_detail', pk=pk)


# 操作留痕视图（搜索不剥离空白；每页 10/30/50 与全站一致）
#
# 模块名/动作名的下拉与筛选**都来自 records.audit_vocab**（单一事实源）：
# 此前下拉是硬编码列表，已经落后于实际词表 —— 缺「通知中心」模块，也缺
# 重置密码/撤销会话/发布公告/任务配置等动作，导致新补的留痕在页面上筛不出来。
# 筛选走 expand_*，历史行里的「更新」「文档创建」「样品」等旧词同样命中。
operation_log_list = make_list_view(
    perm_module='system', template_name='records/operation_log_list.html',
    page_var='logs', model=OperationLog,
    search_fields=['operator', 'operator_username', 'object_identifier', 'change_summary'],
    filters=[
        ('module_type', audit_vocab.filter_by_module, None, 'module_filter'),
        ('operation_type', audit_vocab.filter_by_action, None, 'operation_filter'),
    ],
    extra_context={
        'module_choices': audit_vocab.MODULE_CHOICES,
        'operation_choices': audit_vocab.ACTION_CHOICES,
    },
)


@perm_required("price_evaluation", "read")
def price_evaluation_detail(request, pk):
    """核价详情视图"""
    evaluation = get_object_or_404(PriceEvaluation, pk=pk)
    if _is_ajax(request):
        return _modal_detail(request, 'records/_price_evaluation_detail_modal.html', {'evaluation': evaluation})
    return render(request, 'records/price_evaluation_detail.html', {'evaluation': evaluation})


@perm_required("insurance", "read")
def insurance_detail(request, pk):
    """保险详情视图"""
    insurance = get_object_or_404(Insurance, pk=pk)
    subject = insurance_grouping.subject_for_record(
        insurance,
        list(Insurance.objects.all()),
        today=timezone.localdate(),
    )
    context = {
        'insurance': insurance,
        'subject': subject,
        'highlight_id': insurance.pk,
        **attachment_services.panel_context(request, insurance),
    }
    if _is_ajax(request):
        return _modal_detail(request, 'records/_insurance_detail_modal.html', context)
    return render(request, 'records/insurance_detail.html', context)


# ---------------------------------------------------------------- 客户台账

customer_ledger_list = make_list_view(
    perm_module='customer_ledger', template_name='records/customer_ledger_list.html',
    page_var='ledgers', model=CustomerLedger,
    search_fields=[
        'customer_name', 'responsible_salesperson', 'credit_code',
        'legal_representative', 'address', 'archive_no', 'remarks',
    ],
    filters=[
        ('customer_name', 'customer_name__icontains'),
        # 客户类型按多对多关联筛选；value 为类型名称字符串。
        ('customer_type', lambda qs, value: qs.filter(customer_types__name=value)),
        ('responsible_salesperson', 'responsible_salesperson'),
        ('company_status', 'company_status'),
        ('attachment', lambda qs, value: (
            qs.filter(attachment__gt='') if value == 'yes'
            else qs.filter(Q(attachment='') | Q(attachment__isnull=True))
        )),
    ],
    filter_options={
        'salespersons': 'responsible_salesperson',
        'company_statuses': 'company_status',
    },
    # 类型下拉直接取字典表，避免历史脏值污染选项。
    option_queries={
        'customer_types': ('name', lambda request: CustomerType.objects.all()),
    },
    extra_context={
        'attachment_choices': [('', '全部'), ('yes', '有附件'), ('no', '无附件')],
    },
)

customer_ledger_add, customer_ledger_edit = make_form_view(
    model=CustomerLedger, form_class=CustomerLedgerForm, perm_module='customer_ledger',
    log_label='客户台账', display_field='customer_name',
    redirect_name='customer_ledger_list', template_name='records/customer_ledger_form.html',
    title_add='新增客户台账', title_edit='编辑客户台账',
)


def _delete_ledger_attachment(obj, obj_id=None):
    """记录删除后同步清理 PDF 附件，避免磁盘孤儿文件。"""
    if obj.attachment:
        obj.attachment.delete(save=False)


def _delete_ledger_files(obj, obj_id):
    """客户台账删除后清理：汇总 PDF + 通用附件（按删除前的 obj_id）。"""
    _delete_ledger_attachment(obj)
    attachment_services.delete_for_object(obj, obj_id)


customer_ledger_delete = make_delete_view(
    model=CustomerLedger, perm_module='customer_ledger', label='客户台账',
    display_field='customer_name', redirect_name='customer_ledger_list',
    after_delete=_delete_ledger_files,
)


CUSTOMER_LEDGER_PURGE_WORD = '清空'


@perm_required("customer_ledger", "delete")
@require_POST
def customer_ledger_purge(request):
    """清空客户台账：删除全部记录（无视筛选与分页），仅超级管理员可用。

    与 batch-delete 的区别是没有 id 清单，删的是表里所有台账；
    因此要求前端回传确认词「清空」，后端再校验一次，避免误触。
    逐条删除以复用 _delete_ledger_files 的附件清理（汇总 PDF + 通用附件）。
    """
    if not getattr(request.user, "is_superuser", False):
        return JsonResponse({'ok': False, 'message': '仅超级管理员可清空客户台账'}, status=403)

    if (request.POST.get('confirm') or '').strip() != CUSTOMER_LEDGER_PURGE_WORD:
        return JsonResponse(
            {'ok': False, 'message': f'请输入「{CUSTOMER_LEDGER_PURGE_WORD}」两个字确认'}, status=400)

    objs = list(CustomerLedger.objects.all())
    if not objs:
        return JsonResponse({'ok': False, 'message': '客户台账已是空的，无需清空'}, status=404)

    total = len(objs)
    for obj in objs:
        obj_id = obj.pk
        obj.delete()
        _delete_ledger_files(obj, obj_id)
    log_operation(
        request, '客户台账', '批量删除', '[客户台账]下的全部记录',
        f'清空客户台账 {total} 条（含附件清理）',
    )
    return JsonResponse({'ok': True, 'message': f'已清空 {total} 条', 'deleted': total})


customer_ledger_export = make_export_view(
    model=CustomerLedger, perm_module='customer_ledger', sheet_title='客户台账', log_label='客户台账',
    filename_base='客户台账', empty_text='当前无客户台账记录，无法导出Excel',
    queryset=lambda request: CustomerLedger.objects.prefetch_related('customer_types'),
    headers=ledger_io.CUSTOMER_LEDGER_HEADERS,
    row_values=ledger_io.ledger_export_row,
    column_width=18,
)


@perm_required("customer_ledger", "read")
def customer_ledger_detail(request, pk):
    ledger = get_object_or_404(CustomerLedger, pk=pk)
    if _is_ajax(request):
        return _modal_detail(request, 'records/_customer_ledger_detail_modal.html', {
            'ledger': ledger,
        })
    return render(request, 'records/customer_ledger_detail.html', {
        'ledger': ledger,
        'credit_changes': ledger.credit_changes.all()[:50],
    })


@perm_required("customer_ledger", "read")
def customer_ledger_attachment(request, pk):
    """附件下载入口：跳转到受保护媒体路由（/media/customer_ledgers/...）。

    真正的鉴权与防穿越由 work_record.urls.protected_media 统一完成，
    这里仅做记录级存在性校验，避免拿到不存在的附件地址。
    """
    ledger = get_object_or_404(CustomerLedger, pk=pk)
    if not ledger.attachment:
        raise Http404('该记录没有附件')
    return redirect(ledger.attachment.url)


@perm_required("customer_ledger", "create")
def customer_ledger_import(request):
    """导入第 1/2 步：上传 Excel → 预览（新增/更新/跳过/错误）。"""
    if request.method != 'POST':
        return render(request, 'records/customer_ledger_import_step1.html')

    upload = request.FILES.get('file')
    overwrite = request.POST.get('overwrite') == '1'
    if not upload:
        return render(request, 'records/customer_ledger_import_step1.html', {
            'error': '请选择要导入的 Excel 文件',
        })
    try:
        rows = ledger_io.parse_excel(upload)
        if not rows:
            raise ValueError('Excel 中没有可导入的数据行')
        preview = ledger_io.build_preview(rows, overwrite=overwrite)
    except ValueError as exc:
        return render(request, 'records/customer_ledger_import_step1.html', {
            'error': str(exc),
        })
    payload = json.dumps(rows, ensure_ascii=False)
    if len(payload.encode('utf-8')) > 2 * 1024 * 1024:
        return render(request, 'records/customer_ledger_import_step1.html', {
            'error': '文件内容过大，无法一次性预览；请拆分为多个 Excel 分批导入。',
        })
    return render(request, 'records/customer_ledger_import_step2.html', {
        'preview': preview,
        'payload': payload,
        'overwrite': overwrite,
        'filename': upload.name,
    })


@perm_required("customer_ledger", "create")
@require_POST
def customer_ledger_import_confirm(request):
    """导入第 3 步：确认写入（单事务全成全败）。"""
    try:
        rows = json.loads(request.POST.get('payload') or '[]')
        if not isinstance(rows, list) or not rows:
            raise ValueError('导入数据已失效，请重新上传文件')
        overwrite = request.POST.get('overwrite') == '1'
        preview = ledger_io.build_preview(rows, overwrite=overwrite)
        if preview['errors']:
            raise ValueError('导入数据校验未通过：' + '；'.join(preview['errors'][:10]))
        if preview['summary']['update'] and not has_perm(
            request.user, 'customer_ledger', 'update'
        ):
            raise ValueError('当前账号缺少编辑权限，无法更新已有记录')
        result = ledger_io.apply_rows(rows, overwrite=overwrite)
    except (ValueError, json.JSONDecodeError) as exc:
        return render(request, 'records/customer_ledger_import_step1.html', {
            'error': str(exc),
        })

    log_operation(
        request, '客户台账', '导入', '[客户台账]下的导入',
        f'导入客户台账: 新增{result["created"]} 更新{result["updated"]} 跳过{result["skipped"]}',
    )
    return render(request, 'records/customer_ledger_import_result.html', {'result': result})


@perm_required("customer_ledger", "read")
def customer_ledger_template(request):
    return ledger_io.template_response()
