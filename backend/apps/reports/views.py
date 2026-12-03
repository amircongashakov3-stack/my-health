import io

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from apps.ai_assistant.services import lab_ai
from apps.prescriptions.views import _private_headers

from . import services
from .forms import LabReportForm, LabScanForm, ResultFormSet
from .models import LabAnalyte, LabAnalyteMerge, LabReport, LabResult
from .parser import format_hint
from django.utils.translation import gettext

PREVIEW_SCALE = 1.6


def own_report(request, pk):
    return get_object_or_404(LabReport.objects.select_related('document'), pk=pk, user=request.user)


def own_analyte(request, pk):
    return get_object_or_404(LabAnalyte, pk=pk, user=request.user)


@login_required
def report_list(request):
    reports = list(LabReport.objects.filter(user=request.user).prefetch_related('results'))
    return render(request, 'reports/list.html', {
        'drafts': [r for r in reports if not r.is_confirmed],
        'confirmed': [r for r in reports if r.is_confirmed],
        'analytes': services.analytes_with_data(request.user)[:8],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def scan(request):
    status = services.scanner_status()
    form = LabScanForm(request.POST or None, request.FILES or None, status=status)
    if request.method == 'POST' and form.is_valid():
        report = services.create_from_upload(request.user, form.checked_upload, form.cleaned_data['method'],
                                             ai_consent=form.cleaned_data.get('ai_consent', False),
                                             request=request)
        level = messages.SUCCESS if report.recognition_status == LabReport.Recognition.OK else messages.WARNING
        messages.add_message(request, level, report.recognition_message or gettext('Document saved.'))
        return redirect('reports:review', pk=report.pk)
    return render(request, 'reports/scan.html', {
        'form': form, 'status': status,
        'max_mb': settings.MAX_UPLOAD_SIZE_MB, 'max_pages': settings.PRESCRIPTION_MAX_PAGES,
    })


@login_required
@require_POST
def new_manual(request):
    report = services.create_manual(request.user, request=request)
    return redirect('reports:review', pk=report.pk)


@login_required
@require_http_methods(['GET', 'POST'])
def review(request, pk):
    report = own_report(request, pk)
    before = services.snapshot(report.pk) if request.method == 'POST' else None
    form = LabReportForm(request.POST or None, instance=report, prefix='rep')
    formset = ResultFormSet(request.POST or None, instance=report, prefix='items')
    if request.method == 'POST':
        if form.is_valid() and formset.is_valid():
            changed = form.has_changed() or formset.has_changed()
            form.save()
            items = formset.save(commit=False)
            for obj in formset.deleted_objects:
                obj.delete()
            next_position = report.results.count()
            for item in items:
                if not item.pk:
                    item.position = next_position
                    next_position += 1
                item.save()
            if changed:
                services.mark_edited(report, request=request, before=before)
            if request.POST.get('action') == 'confirm':
                problems = services.confirm(report, request=request)
                if problems:
                    for problem in problems[:12]:
                        messages.error(request, problem)
                    return redirect('reports:review', pk=pk)
                waiting = services.pending_grouping(request.user, report).count()
                messages.success(request, gettext('Lab report confirmed.') + (
                    gettext(' Choose how {waiting} result(s) should appear in your test history (below).').format(waiting=waiting) if waiting
                    else gettext(' Its results were added to the tests you already track.')))
                return redirect(f'/app/lab-reports/{pk}/' + ('#history-grouping' if waiting else ''))
            messages.success(request, gettext('Draft saved. Confirm it when every row is checked.'))
            return redirect('reports:review', pk=pk)
        messages.error(request, gettext('Please correct the highlighted fields.'))
    return render(request, 'reports/review.html', {
        'report': report, 'form': form, 'formset': formset,
        'format_hint': format_hint(report.recognised_text),
        'pages': range(1, (report.document.pages if report.document else 0) + 1),
    })


@login_required
def detail(request, pk):
    report = own_report(request, pk)
    if not report.is_confirmed:
        return redirect('reports:review', pk=pk)
    results = list(report.results.select_related('analyte'))
    return render(request, 'reports/detail.html', {
        'report': report, 'results': results,
        'out_of_range': sum(1 for r in results if r.is_out_of_range),
        'unknown_range': sum(1 for r in results if r.flag == 'unknown'),
        'explained': services.render_explanation(report),
        'versions': report.versions.all()[:20],
        'pending': [(r, services.grouping_options(request.user, r))
                    for r in services.pending_grouping(request.user, report)],
        'ai_status': lab_ai.status(),
        'explanation_note': services.EXPLANATION_NOTE,
        'pages': range(1, (report.document.pages if report.document else 0) + 1),
        'others': LabReport.objects.filter(user=request.user, status=LabReport.Status.CONFIRMED).exclude(pk=pk),
    })


@login_required
@require_POST
def explain(request, pk):
    report = own_report(request, pk)
    if not report.is_confirmed:
        raise Http404
    try:
        explanation = services.explain(report, consent=request.POST.get('ai_consent') == 'on', request=request)
    except lab_ai.AIConsentRequired as exc:
        messages.error(request, str(exc))
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        level = messages.SUCCESS if explanation.status == 'shown' else messages.WARNING
        messages.add_message(request, level, explanation.message or gettext('Descriptions added below.'))
    return redirect(f'/app/lab-reports/{pk}/#explanation')


@login_required
@never_cache
def document_file(request, pk):
    report = own_report(request, pk)
    document = report.document
    if document is None or not document.file:
        raise Http404
    response = FileResponse(document.file.open('rb'), content_type=document.content_type,
                            as_attachment=request.GET.get('download') == '1',
                            filename=f'lab-report-{report.pk}.{document.extension}')
    return _private_headers(response)


@login_required
@never_cache
def document_page(request, pk, page):
    report = own_report(request, pk)
    document = report.document
    if document is None or not document.file or not 1 <= page <= document.pages:
        raise Http404
    if not document.is_pdf:
        return document_file(request, pk)
    import pypdfium2 as pdfium
    with document.file.open('rb') as handle:
        pdf = pdfium.PdfDocument(handle.read())
    try:
        image = pdf[page - 1].render(scale=PREVIEW_SCALE).to_pil()
    finally:
        pdf.close()
    buffer = io.BytesIO()
    image.convert('RGB').save(buffer, 'PNG', optimize=True)
    return _private_headers(HttpResponse(buffer.getvalue(), content_type='image/png'))


@login_required
@require_http_methods(['GET', 'POST'])
def document_delete(request, pk):
    report = own_report(request, pk)
    if report.document is None:
        raise Http404
    if request.method == 'POST':
        services.delete_document(report, request=request)
        messages.success(request, gettext('The document was deleted. Your results are kept.'))
        return redirect('reports:detail' if report.is_confirmed else 'reports:review', pk=pk)
    return render(request, 'reports/confirm_delete.html', {'report': report, 'document_only': True})


@login_required
@require_http_methods(['GET', 'POST'])
def delete(request, pk):
    report = own_report(request, pk)
    if request.method == 'POST':
        services.delete_report(report, request=request)
        messages.success(request, gettext('Lab report and its document were deleted.'))
        return redirect('reports:list')
    return render(request, 'reports/confirm_delete.html', {'report': report, 'document_only': False})


@login_required
def analyte_list(request):
    return render(request, 'reports/analytes.html', {'rows': services.analytes_with_data(request.user)})


@login_required
def analyte_detail(request, pk):
    analyte = own_analyte(request, pk)
    points = services.series(request.user, analyte)
    if not points:
        raise Http404
    return render(request, 'reports/analyte.html', {
        'analyte': analyte, 'points': points, 'candidates': services.merge_candidates(request.user, analyte),
        'merges': analyte.merged_names.filter(undone_at__isnull=True),
        'chart': {'name': analyte.name, 'unit': analyte.unit, 'points': points},
    })


@login_required
@require_http_methods(['GET', 'POST'])
def analyte_merge(request, pk):
    """Combining two names needs a confirmation page (shows both tests and units)."""
    source = own_analyte(request, pk)
    target_id = request.POST.get('target') or request.GET.get('target', '')
    if not str(target_id).isdigit():
        raise Http404
    target = own_analyte(request, int(target_id))
    if request.method == 'POST' and request.POST.get('confirm') == 'yes':
        try:
            services.merge_analytes(request.user, source, target, request=request)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('reports:analyte', pk=pk)
        messages.success(request, gettext('“{name}” is now shown together with “{name2}”. You can separate them again on this page.').format(name=source.name, name2=target.name))
        return redirect('reports:analyte', pk=target.pk)
    if source.unit_key != target.unit_key or source.pk == target.pk:
        messages.error(request, gettext('Tests with different units cannot be combined.'))
        return redirect('reports:analyte', pk=pk)
    return render(request, 'reports/merge_confirm.html', {
        'source': source, 'target': target,
        'source_points': services.series(request.user, source),
        'target_points': services.series(request.user, target),
    })


@login_required
@require_POST
def analyte_unmerge(request, pk, merge_pk):
    analyte = own_analyte(request, pk)
    merge = get_object_or_404(LabAnalyteMerge, pk=merge_pk, user=request.user, target=analyte)
    try:
        restored = services.undo_merge(request.user, merge, request=request)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect('reports:analyte', pk=pk)
    messages.success(request, gettext('“{name}” is shown as a separate test again.').format(name=restored.name))
    return redirect('reports:analyte', pk=pk)


@login_required
def compare(request):
    reports = list(LabReport.objects.filter(user=request.user, status=LabReport.Status.CONFIRMED))
    by_id = {str(r.pk): r for r in reports}
    first, second = by_id.get(request.GET.get('a', '')), by_id.get(request.GET.get('b', ''))
    rows = services.compare_reports(request.user, first, second) if first and second and first != second else []
    return render(request, 'reports/compare.html', {
        'reports': reports, 'first': first, 'second': second, 'rows': rows,
        'same': first is not None and first == second,
    })


@login_required
@require_POST
def explanation_match(request, pk, result_id):
    """Accept or reject an AI-suggested reviewed description for one result."""
    report = own_report(request, pk)
    decision = request.POST.get('decision')
    if decision not in ('accept', 'reject'):
        raise Http404
    try:
        services.decide_match(request.user, report, result_id, decision == 'accept', request=request)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, gettext('Description shown.') if decision == 'accept'
                         else gettext('Suggestion removed. It will not be suggested again for this test.'))
    return redirect(f'/app/lab-reports/{pk}/#explanation')


@login_required
@require_POST
def group_result(request, pk):
    """Add confirmed results to the history: as a new test, or to an existing
    test with the same unit. Always the user's explicit choice."""
    report = own_report(request, pk)
    pending = {r.pk: r for r in services.pending_grouping(request.user, report)}
    choice = request.POST.get('choice', '')
    try:
        if request.POST.get('all') == 'new':
            for result in pending.values():
                services.track_as_new(request.user, result, request=request)
            messages.success(request, gettext('{len} result(s) added to your history as their own tests.').format(len=len(pending)))
        else:
            result = pending.get(int(request.POST.get('result', '0') or 0))
            if result is None:
                raise Http404
            if choice == 'new':
                services.track_as_new(request.user, result, request=request)
            elif choice.isdigit():
                analyte = get_object_or_404(LabAnalyte, pk=int(choice), user=request.user)
                services.assign_to(request.user, result, analyte, request=request)
            else:
                raise Http404
            messages.success(request, gettext('“{name}” was added to your history.').format(name=result.name))
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect(f'/app/lab-reports/{pk}/#history-grouping')


@login_required
@require_POST
def ungroup_result(request, pk, result_id):
    report = own_report(request, pk)
    result = get_object_or_404(LabResult, pk=result_id, report=report)
    services.ungroup(request.user, result, request=request)
    messages.success(request, gettext('“{name}” was taken out of the test history. It stays in this report.').format(name=result.name))
    return redirect(f'/app/lab-reports/{pk}/#history-grouping')
