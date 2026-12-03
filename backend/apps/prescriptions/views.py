import io

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from . import services
from .forms import ItemFormSet, PrescriptionForm, ScanForm
from .models import Prescription
from django.utils.translation import gettext

PREVIEW_SCALE = 1.6


def own_prescription(request, pk):
    """Only the owner's prescriptions resolve; anything else is a 404."""
    return get_object_or_404(Prescription.objects.select_related('document'), pk=pk,
                             user=request.user)


@login_required
def prescription_list(request):
    qs = Prescription.objects.filter(user=request.user).prefetch_related('items')
    return render(request, 'prescriptions/list.html', {
        'drafts': [p for p in qs if p.status == Prescription.Status.DRAFT],
        'confirmed': [p for p in qs if p.status == Prescription.Status.CONFIRMED],
    })


@login_required
@require_http_methods(['GET', 'POST'])
def scan(request):
    status = services.scanner_status()
    form = ScanForm(request.POST or None, request.FILES or None, status=status)
    if request.method == 'POST' and form.is_valid():
        prescription = services.create_from_upload(
            request.user, form.checked_upload, form.cleaned_data['method'],
            ai_consent=form.cleaned_data.get('ai_consent', False), request=request)
        level = messages.SUCCESS if prescription.recognition_status == Prescription.Recognition.OK \
            else messages.WARNING
        messages.add_message(request, level, prescription.recognition_message or gettext('Document saved.'))
        return redirect('prescriptions:review', pk=prescription.pk)
    return render(request, 'prescriptions/scan.html', {
        'form': form, 'status': status,
        'max_mb': settings.MAX_UPLOAD_SIZE_MB, 'max_pages': settings.PRESCRIPTION_MAX_PAGES,
    })


@login_required
@require_POST
def new_manual(request):
    prescription = services.create_manual(request.user, request=request)
    return redirect('prescriptions:review', pk=prescription.pk)


@login_required
@require_http_methods(['GET', 'POST'])
def review(request, pk):
    prescription = own_prescription(request, pk)
    form = PrescriptionForm(request.POST or None, instance=prescription, prefix='rx')
    formset = ItemFormSet(request.POST or None, instance=prescription, prefix='items')

    if request.method == 'POST':
        if form.is_valid() and formset.is_valid():
            changed = form.has_changed() or formset.has_changed()
            form.save()
            items = formset.save(commit=False)
            for obj in formset.deleted_objects:
                obj.delete()
            next_position = prescription.items.count()
            for item in items:
                if not item.pk:
                    item.position = next_position
                    next_position += 1
                item.save()
            if changed:
                services.mark_edited(prescription, request=request,
                                     changed=sorted(form.changed_data) or None)
            if request.POST.get('action') == 'confirm':
                problems = services.confirm(prescription, request=request)
                if problems:
                    for problem in problems:
                        messages.error(request, problem)
                    return redirect('prescriptions:review', pk=pk)
                messages.success(request, gettext('Prescription confirmed and saved to your profile.'))
                return redirect('prescriptions:detail', pk=pk)
            messages.success(request, gettext('Draft saved. Confirm it when every line is checked.'))
            return redirect('prescriptions:review', pk=pk)
        messages.error(request, gettext('Please correct the highlighted fields.'))

    return render(request, 'prescriptions/review.html', {
        'prescription': prescription, 'form': form, 'formset': formset,
        'pages': range(1, (prescription.document.pages if prescription.document else 0) + 1),
    })


@login_required
def detail(request, pk):
    prescription = own_prescription(request, pk)
    if prescription.status == Prescription.Status.DRAFT:
        return redirect('prescriptions:review', pk=pk)
    return render(request, 'prescriptions/detail.html', {
        'prescription': prescription,
        'pages': range(1, (prescription.document.pages if prescription.document else 0) + 1),
    })


def _private_headers(response):
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    if response.get('Content-Type', '').startswith('image/'):
        # Images need nothing else. (Not applied to PDFs: it would block the
        # browser's built-in PDF viewer.)
        response['Content-Security-Policy'] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
    return response


def serve_document(prescription, download=False):
    """FileResponse for a prescription's original upload (caller checks ownership)."""
    document = prescription.document
    if document is None or not document.file:
        raise Http404(gettext('No document'))
    response = FileResponse(document.file.open('rb'), content_type=document.content_type,
                            as_attachment=download,
                            filename=f'prescription-{prescription.pk}.{document.extension}')
    return _private_headers(response)


@login_required
@never_cache
def document_file(request, pk):
    """The original upload, for the owner only."""
    return serve_document(own_prescription(request, pk), request.GET.get('download') == '1')


@login_required
@never_cache
def document_preview(request, pk, page):
    """A page of the document as an image (PDF pages are rendered on the server)."""
    prescription = own_prescription(request, pk)
    document = prescription.document
    if document is None or not document.file or not 1 <= page <= document.pages:
        raise Http404(gettext('No such page'))
    if not document.is_pdf:
        return serve_document(prescription)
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
def delete(request, pk):
    prescription = own_prescription(request, pk)
    if request.method == 'POST':
        services.delete_prescription(prescription, request=request)
        messages.success(request, gettext('Prescription and its document were deleted.'))
        return redirect('prescriptions:list')
    return render(request, 'prescriptions/confirm_delete.html', {'prescription': prescription})


@login_required
@require_http_methods(['GET', 'POST'])
def delete_document(request, pk):
    prescription = own_prescription(request, pk)
    if prescription.document is None:
        raise Http404(gettext('No document'))
    if request.method == 'POST':
        services.delete_document(prescription, request=request)
        messages.success(request, gettext('The document was deleted. Your medicines are kept.'))
        return redirect('prescriptions:detail' if prescription.is_confirmed else 'prescriptions:review',
                        pk=pk)
    return render(request, 'prescriptions/confirm_delete_document.html', {'prescription': prescription})
