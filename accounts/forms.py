from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

from .models import StudentProfile


class StaffAwareAuthenticationForm(AuthenticationForm):
    def clean(self):
        try:
            return super().clean()
        except ValidationError as error:
            if error.code != 'invalid_login':
                raise
            username = self.cleaned_data.get('username')
            password = self.cleaned_data.get('password')
            if username and password:
                try:
                    user = get_user_model()._default_manager.get_by_natural_key(username)
                except get_user_model().DoesNotExist:
                    raise error
                profile = getattr(user, 'studentprofile', None)
                if not user.is_active and profile and user.check_password(password):
                    if profile.email_verified_at is None:
                        raise ValidationError(
                            'Verify your email address before signing in. Check your inbox or request another verification link.',
                            code='email_unverified',
                        )
                    if profile.is_teacher or profile.is_counselor:
                        if profile.staff_access_status == StudentProfile.StaffAccessStatus.DISABLED:
                            raise ValidationError(
                                'This staff account has been disabled. Contact the counselor administrator.',
                                code='disabled_staff',
                            )
                        raise ValidationError(
                            'Your email is verified, but this staff account is awaiting administrator approval.',
                            code='pending_staff',
                        )
            raise


class EmailVerificationResendForm(forms.Form):
    email = forms.EmailField(label='Email address')

    def clean_email(self):
        return self.cleaned_data['email'].strip()


class RegistrationForm(UserCreationForm):
    username = forms.CharField(
        max_length=150,
        validators=[RegexValidator(r'^[\w.@+ -]+\Z', 'Use letters, numbers, spaces, and @/./+/-/_ only.')],
        help_text='Up to 150 characters. Letters, numbers, spaces, and @/./+/-/_ are allowed.',
    )

    def _get_validation_exclusions(self):
        exclusions = super()._get_validation_exclusions()
        # Django's built-in User model rejects spaces; the form validates and checks uniqueness instead.
        exclusions.add('username')
        return exclusions

    def clean_email(self):
        email = self.cleaned_data['email']
        if get_user_model().objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError('An account with this email address already exists.')
        return email


class StudentRegistrationForm(RegistrationForm):
    email = forms.EmailField(required=True)
    year_level = forms.ChoiceField(
        choices=[('', 'Select grade level')] + [(str(grade), f'Grade {grade}') for grade in range(7, 13)],
        label='Grade level',
    )
    program = forms.ChoiceField(
        choices=[('', 'Select strand')] + [(strand, strand) for strand in ('STEM', 'GAS', 'ABM', 'HUMSS', 'TVL')],
        required=False,
        label='Strand',
    )
    age = forms.IntegerField(min_value=10, max_value=100, required=False)
    section = forms.CharField(max_length=50, required=False)

    class Meta:
        model = User
        fields = ('username', 'email', 'password1', 'password2', 'year_level', 'program', 'age', 'section')

    def clean(self):
        cleaned_data = super().clean()
        grade = cleaned_data.get('year_level')
        if grade in ('11', '12') and not cleaned_data.get('program') and 'program' not in self.errors:
            self.add_error('program', 'Select a strand for Grade 11 or Grade 12.')
        elif grade in ('7', '8', '9', '10'):
            cleaned_data['program'] = ''
        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.is_active = False
        if commit:
            user.save()
            StudentProfile.objects.create(
                user=user,
                program=self.cleaned_data['program'],
                year_level=self.cleaned_data['year_level'],
                age=self.cleaned_data.get('age'),
                section=self.cleaned_data.get('section', ''),
            )
        return user


class TeacherRegistrationForm(RegistrationForm):
    email = forms.EmailField(required=True)
    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    phone_number = forms.CharField(max_length=30, required=True, label='Contact number')
    program = forms.CharField(max_length=100, required=True, label='Department or office')

    class Meta:
        model = User
        fields = (
            'username', 'first_name', 'last_name', 'email', 'password1', 'password2',
            'phone_number', 'program',
        )

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.first_name = self.cleaned_data['first_name']
        user.last_name = self.cleaned_data['last_name']
        user.is_active = False
        if commit:
            user.save()
            StudentProfile.objects.create(
                user=user,
                program=self.cleaned_data['program'],
                phone_number=self.cleaned_data['phone_number'],
                is_teacher=True,
                is_teacher_approved=False,
            )
        return user


class CounselorRegistrationForm(TeacherRegistrationForm):
    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_active = False
        if commit:
            user.save()
            StudentProfile.objects.create(
                user=user,
                program=self.cleaned_data['program'],
                phone_number=self.cleaned_data['phone_number'],
                is_counselor=True,
            )
        return user
