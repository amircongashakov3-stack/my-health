"""Family Health.

Design (see README):
* Every family member has an isolated medical profile: ``profile_user``. For a
  dependent profile (a child, or an adult managed by someone) it is a
  dedicated profile account (``User.is_family_profile``; no password, cannot
  sign in). For a linked adult it is that adult's own account — linked only
  after the adult accepted an invitation (their consent).
* All existing medical modules keep working unchanged: records belong to the
  profile account; the profile-context middleware lets an authorised person
  act in that profile on medical pages only, within their role.
* A relationship never grants access. Access exists only as a FamilyAccess row
  with status "granted": the owner of a dependent profile (after confirming
  guardian/representative authority, which is recorded as a declaration, not
  verified), or a person who accepted an invitation.
"""

import hashlib
import secrets
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.prescriptions.models import get_private_storage
from django.utils.translation import gettext, gettext_lazy

INVITATION_DAYS = 7


def photo_upload_to(instance, filename):
    return f'family_photos/{instance.owner_id}/{uuid.uuid4().hex}.jpg'


def age_on(birth, day):
    return day.year - birth.year - ((day.month, day.day) < (birth.month, birth.day))


class FamilyMember(models.Model):
    class Relationship(models.TextChoices):
        SPOUSE = 'spouse', gettext_lazy('Spouse')
        SON = 'son', gettext_lazy('Son')
        DAUGHTER = 'daughter', gettext_lazy('Daughter')
        FATHER = 'father', gettext_lazy('Father')
        MOTHER = 'mother', gettext_lazy('Mother')
        BROTHER = 'brother', gettext_lazy('Brother')
        SISTER = 'sister', gettext_lazy('Sister')
        GRANDPARENT = 'grandparent', gettext_lazy('Grandparent')
        OTHER = 'other', gettext_lazy('Other')

    class Kind(models.TextChoices):
        DEPENDENT = 'dependent', gettext_lazy('Profile managed by you')
        LINKED = 'linked', gettext_lazy("Linked to the person's own account")

    class Authority(models.TextChoices):
        PARENT_GUARDIAN = 'parent_guardian', gettext_lazy('I am the parent or legal guardian')
        LEGAL_REPRESENTATIVE = 'legal_representative', gettext_lazy('I am a legal representative or authorised caregiver')
        ADULT_CONSENT = 'adult_consent', gettext_lazy('This adult agreed that I keep their health records')
        ACCOUNT_CONSENT = 'account_consent', gettext_lazy('Consent given by the person in MY HEALTH')

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='family_members')
    profile_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                     related_name='family_memberships',
                                     help_text=gettext_lazy('Owns this person\'s medical records.'))
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.DEPENDENT)
    full_name = models.CharField(max_length=150)
    date_of_birth = models.DateField()
    relationship = models.CharField(max_length=12, choices=Relationship.choices)
    photo = models.ImageField(storage=get_private_storage, upload_to=photo_upload_to, null=True, blank=True)
    authority_basis = models.CharField(max_length=24, choices=Authority.choices)
    authority_confirmed_at = models.DateTimeField(
        help_text=gettext_lazy('When the owner made the declaration (not verified by MY HEALTH), or the person consented.'))
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['full_name', 'id']
        constraints = [models.UniqueConstraint(fields=['owner', 'profile_user'], name='one_member_per_profile')]

    def __str__(self):
        return self.full_name

    @property
    def age(self):
        return age_on(self.date_of_birth, timezone.localdate())

    @property
    def is_minor(self):
        return self.age < 18

    @property
    def is_archived(self):
        return self.archived_at is not None

    @property
    def is_linked(self):
        return self.kind == self.Kind.LINKED

    def clean(self):
        if self.date_of_birth and self.date_of_birth > timezone.localdate():
            raise ValidationError({'date_of_birth': gettext('The date of birth cannot be in the future.')})
        if self.date_of_birth and self.date_of_birth.year < 1900:
            raise ValidationError({'date_of_birth': gettext('Check the year of birth.')})

    def delete_photo(self):
        if self.photo:
            self.photo.storage.delete(self.photo.name)


class FamilyAccess(models.Model):
    """Who may open a family member's medical profile, and with which role."""

    class Role(models.TextChoices):
        OWNER = 'owner', gettext_lazy('Owner')
        EDITOR = 'editor', gettext_lazy('Editor')
        CAREGIVER = 'caregiver', gettext_lazy('Caregiver')
        VIEWER = 'viewer', gettext_lazy('Viewer')

    class Status(models.TextChoices):
        GRANTED = 'granted', gettext_lazy('Granted')
        REVOKED = 'revoked', gettext_lazy('Revoked')

    member = models.ForeignKey(FamilyMember, on_delete=models.CASCADE, related_name='accesses')
    grantee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='family_accesses')
    role = models.CharField(max_length=10, choices=Role.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.GRANTED)
    consent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+', help_text=gettext_lazy('Who consented to this access.'))
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')
    granted_at = models.DateTimeField(default=timezone.now)
    # Stage 16: exporting medical data (PDF/CSV) is a SEPARATE permission. The owner may always export;
    # editors, caregivers and viewers only when the owner/guardian (or the adult themselves) allows it.
    # Existing grants stay False, so nobody silently gains export rights.
    can_export = models.BooleanField(default=False)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')

    class Meta:
        ordering = ['member', 'role', 'id']
        constraints = [models.UniqueConstraint(fields=['member', 'grantee'], name='one_access_per_member_grantee')]

    @property
    def is_active(self):
        return self.status == self.Status.GRANTED and self.revoked_at is None


def hash_token(token):
    return hashlib.sha256((token or '').encode()).hexdigest()


class FamilyInvitation(models.Model):
    class Kind(models.TextChoices):
        SHARE_PROFILE = 'share_profile', gettext_lazy("Share a family member's profile with the recipient")
        REQUEST_ACCESS = 'request_access', gettext_lazy("Ask the recipient for access to their own records")

    class Status(models.TextChoices):
        PENDING = 'pending', gettext_lazy('Waiting for an answer')
        ACCEPTED = 'accepted', gettext_lazy('Accepted')
        REJECTED = 'rejected', gettext_lazy('Rejected')
        CANCELLED = 'cancelled', gettext_lazy('Cancelled')
        EXPIRED = 'expired', gettext_lazy('Expired')

    inviter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='family_invitations_sent')
    kind = models.CharField(max_length=16, choices=Kind.choices)
    member = models.ForeignKey(FamilyMember, null=True, blank=True, on_delete=models.CASCADE, related_name='invitations')
    recipient_email = models.EmailField()
    relationship = models.CharField(max_length=12, choices=FamilyMember.Relationship.choices, blank=True)
    requested_role = models.CharField(max_length=10, choices=FamilyAccess.Role.choices)
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    responded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='+')

    class Meta:
        ordering = ['-created_at', '-id']

    @staticmethod
    def new_token():
        return secrets.token_urlsafe(32)

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_open(self):
        return self.status == self.Status.PENDING and not self.is_expired
