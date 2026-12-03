from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy


class AuditLog(models.Model):
    """Record of security-relevant actions.

    Never store passwords, tokens, reset links or field *values* here —
    only the type of action and non-secret metadata (e.g. changed field
    names).
    """

    class Action(models.TextChoices):
        REGISTER = 'register', gettext_lazy('Account created')
        LOGIN = 'login', gettext_lazy('Signed in')
        LOGIN_FAILED = 'login_failed', gettext_lazy('Failed sign-in attempt')
        LOGOUT = 'logout', gettext_lazy('Signed out')
        PROFILE_UPDATE = 'profile_update', gettext_lazy('Profile updated')
        PASSWORD_CHANGE = 'password_change', gettext_lazy('Password changed')
        PASSWORD_RESET_REQUEST = 'password_reset_request', gettext_lazy('Password reset requested')
        PASSWORD_RESET_COMPLETE = 'password_reset_complete', gettext_lazy('Password reset completed')
        HEALTH_PROFILE_UPDATE = 'health_profile_update', gettext_lazy('Health profile updated')
        MEASUREMENT_CREATE = 'measurement_create', gettext_lazy('Measurement added')
        MEASUREMENT_UPDATE = 'measurement_update', gettext_lazy('Measurement edited')
        MEASUREMENT_DELETE = 'measurement_delete', gettext_lazy('Measurement deleted')
        PRESCRIPTION_CREATE = 'prescription_create', gettext_lazy('Prescription added')
        PRESCRIPTION_UPLOAD = 'prescription_upload', gettext_lazy('Prescription document uploaded')
        PRESCRIPTION_RECOGNISE = 'prescription_recognise', gettext_lazy('Prescription recognition run')
        AI_CONSENT = 'ai_consent', gettext_lazy('Consent given to send a document to AI')
        PRESCRIPTION_UPDATE = 'prescription_update', gettext_lazy('Prescription edited')
        PRESCRIPTION_CONFIRM = 'prescription_confirm', gettext_lazy('Prescription confirmed')
        PRESCRIPTION_DELETE = 'prescription_delete', gettext_lazy('Prescription deleted')
        MEDICATION_CREATE = 'medication_create', gettext_lazy('Medicine added')
        MEDICATION_UPDATE = 'medication_update', gettext_lazy('Medicine edited')
        MEDICATION_DELETE = 'medication_delete', gettext_lazy('Medicine deleted')
        SCHEDULE_UPDATE = 'schedule_update', gettext_lazy('Medicine schedule changed')
        STOCK_UPDATE = 'stock_update', gettext_lazy('Medicine stock changed by you')
        LAB_REPORT_CREATE = 'lab_report_create', gettext_lazy('Lab report added')
        LAB_REPORT_UPLOAD = 'lab_report_upload', gettext_lazy('Lab report document uploaded')
        LAB_REPORT_RECOGNISE = 'lab_report_recognise', gettext_lazy('Lab report recognition run')
        LAB_REPORT_UPDATE = 'lab_report_update', gettext_lazy('Lab report edited')
        LAB_REPORT_CONFIRM = 'lab_report_confirm', gettext_lazy('Lab report confirmed')
        LAB_REPORT_DELETE = 'lab_report_delete', gettext_lazy('Lab report deleted')
        LAB_EXPLANATION = 'lab_explanation', gettext_lazy('AI explanation of lab results requested')
        LAB_ANALYTE_MERGE = 'lab_analyte_merge', gettext_lazy('Lab analytes merged')
        LAB_ANALYTE_UNMERGE = 'lab_analyte_unmerge', gettext_lazy('Lab analytes separated')
        LAB_RESULT_GROUP = 'lab_result_group', gettext_lazy('Lab result added to a test history')
        LAB_CATALOG_MATCH = 'lab_catalog_match', gettext_lazy('AI-suggested description accepted or rejected')
        PRODUCT_LINK = 'product_link', gettext_lazy('Medicine product link confirmed or removed')
        COMPARISON_SAVE = 'comparison_save', gettext_lazy('Medicine comparison saved or deleted')
        FAMILY_MEMBER = 'family_member', gettext_lazy('Family member created, changed or archived')
        FAMILY_INVITATION = 'family_invitation', gettext_lazy('Family invitation created or answered')
        FAMILY_ACCESS = 'family_access', gettext_lazy('Family access changed or revoked')
        FAMILY_SWITCH = 'family_switch', gettext_lazy('Medical profile switched')
        FAMILY_DENIED = 'family_denied', gettext_lazy('Family profile access denied')
        APPOINTMENT = 'appointment', gettext_lazy('Appointment requested or changed')
        REVIEW = 'review', gettext_lazy('Review written, reported or moderated')
        CONVERSATION = 'conversation', gettext_lazy('Conversation started, message sent or closed')
        PROVIDER = 'provider', gettext_lazy('Provider application, approval or profile change')
        VERIFICATION = 'verification', gettext_lazy('Verification status changed')
        AI_ASSISTANT = 'ai_assistant', gettext_lazy('AI Health Assistant conversation or request')
        REPORT_EXPORT = 'report_export', gettext_lazy('Health report or data exported')
        # Stage 15 — administration (metadata only, never medical content)
        ADMIN_ACCESS = 'admin_access', gettext_lazy('Administration dashboard opened')
        ADMIN_DENIED = 'admin_denied', gettext_lazy('Administrative permission denied')
        ROLE_CHANGE = 'role_change', gettext_lazy('Administrative role changed')
        ACCOUNT_STATUS = 'account_status', gettext_lazy('Account suspended or reactivated')
        SESSIONS_REVOKED = 'sessions_revoked', gettext_lazy('Sessions revoked by an administrator')
        MODERATION = 'moderation', gettext_lazy('Content moderation decision')
        DIRECTORY_CHANGE = 'directory_change', gettext_lazy('Directory or catalog changed by an administrator')
        CONFIG_CHANGE = 'config_change', gettext_lazy('Configuration or feature flag changed')
        ANNOUNCEMENT = 'announcement', gettext_lazy('System announcement created or published')
        SUPPORT_TICKET = 'support_ticket', gettext_lazy('Support ticket created or changed')
        ADMIN_EXPORT = 'admin_export', gettext_lazy('Administrative export')
        NOTIFICATION_RETRY = 'notification_retry', gettext_lazy('Failed notification deliveries retried')
        # Stage 16
        MFA_CHANGE = 'mfa_change', gettext_lazy('Two-step verification enabled, disabled or recovery codes renewed')
        MFA_FAILED = 'mfa_failed', gettext_lazy('Wrong two-step verification code')
        MFA_RECOVERY_USED = 'mfa_recovery_used', gettext_lazy('Recovery code used')
        MFA_VERIFIED = 'mfa_verified', gettext_lazy('Two-step verification completed')
        LOGIN_THROTTLED = 'login_throttled', gettext_lazy('Sign-in blocked after too many attempts')
        EXPORT_PERMISSION = 'export_permission', gettext_lazy('Medical export permission granted or revoked')
        EXPORT_DENIED = 'export_denied', gettext_lazy('Medical export refused')
        AUDIT_PRUNED = 'audit_pruned', gettext_lazy('Old audit events removed by retention')
        MALWARE_BLOCKED = 'malware_blocked', gettext_lazy('Upload rejected by virus scanner')
        # Stage 17.1 — Sleep & Recovery (ids and record type only; never times, durations or notes)
        SLEEP_RECORD_CREATE = 'sleep_record_create', gettext_lazy('Sleep record added')
        SLEEP_RECORD_UPDATE = 'sleep_record_update', gettext_lazy('Sleep record edited')
        SLEEP_RECORD_DELETE = 'sleep_record_delete', gettext_lazy('Sleep record deleted')
        SLEEP_PLAN_UPDATE = 'sleep_plan_update', gettext_lazy('Sleep settings changed')

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name='audit_logs')
    # Stage 9: who actually performed the action when it differs from ``user``
    # (a caregiver acting in a family member's medical profile).
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                              on_delete=models.SET_NULL, related_name='audit_actions')
    action = models.CharField(max_length=40, choices=Action.choices, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        # Stage 16: sign-in throttling and MFA failure counts filter by action/user within a time window.
        indexes = [models.Index(fields=['action', 'created_at'], name='audit_action_time_idx'),
                   models.Index(fields=['user', 'action', 'created_at'], name='audit_user_action_time_idx'),
                   models.Index(fields=['action', 'ip_address', 'created_at'], name='audit_action_ip_time_idx')]

    def __str__(self):
        return f'{self.created_at:%Y-%m-%d %H:%M} {self.action} ({self.user_id})'
