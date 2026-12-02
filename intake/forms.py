from django import forms

from .constants import CURRENT_SURVEY_VERSION
from .models import IntakeResponse


LIKERT_CHOICES = [
    ('1', '1 = Never / Strongly Disagree'),
    ('2', '2 = Seldom / Disagree'),
    ('3', '3 = Sometimes / Neutral'),
    ('4', '4 = Often / Agree'),
    ('5', '5 = Always / Strongly Agree'),
]

SURVEY_BLOCKS = [
    (
        'Academic Burnout (CBI-Student Version)',
        'This part focuses on physical and emotional exhaustion.',
        [f'q{i}' for i in range(1, 8)],
    ),
    (
        'Academic Stress & Workload (PAS Subset)',
        'This part measures perceived workload severity and academic pressure.',
        [f'q{i}' for i in range(8, 13)],
    ),
    (
        'Social Media Usage (SMAS-6)',
        'Validated 6-item scale measuring behavioral attachment and disruptions caused by social media.',
        [f'q{i}' for i in range(13, 19)],
    ),
    (
        'Sleep Patterns & Habits (Modified Behavioral Sleep Index)',
        'Captures sleep quality and nightly routine disruption behaviors.',
        [f'q{i}' for i in range(19, 23)],
    ),
]

QUESTION_LABELS = {
    'q1': 'Q1. Do you feel worn out at the end of the school day?',
    'q2': 'Q2. Are you exhausted in the morning at the thought of another day at school?',
    'q3': 'Q3. Do you feel that every school hour is tiring for you?',
    'q4': 'Q4. Do you have enough energy for family and friends during leisure time?',
    'q5': 'Q5. Are your studies emotionally exhausting?',
    'q6': 'Q6. Do your studies frustrate you?',
    'q7': 'Q7. Do you feel burnout because of your studies?',
    'q8': 'Q8. How often do you feel overwhelmed by the amount of homework given?',
    'q9': 'Q9. How often do you feel you lack enough time to prepare for exams?',
    'q10': 'Q10. How often do you struggle to keep up with your weekly study workload?',
    'q11': 'Q11. How often do you feel extreme pressure regarding your grades?',
    'q12': 'Q12. How often does your class schedule make you feel overwhelmed?',
    'q13': 'Q13. I spend more time on social media than I intend to.',
    'q14': 'Q14. I feel anxious or restless when I cannot check my notifications.',
    'q15': 'Q15. I have tried to cut down my social media use but failed.',
    'q16': 'Q16. I neglect my hobbies or school activities to spend time on social media.',
    'q17': 'Q17. I lose sleep because I am scrolling on social media late at night.',
    'q18': 'Q18. My school performance or study habits have suffered because of social media.',
    'q19': 'Q19. How often do you get less than 6 hours of sleep on a school night?',
    'q20': 'Q20. How often do you have trouble falling asleep within 30 minutes of going to bed?',
    'q21': 'Q21. How often do you wake up in the middle of the night and struggle to fall back asleep?',
    'q22': 'Q22. How often do you use your phone or computer while lying in bed immediately before going to sleep?',
}


class IntakeResponseForm(forms.ModelForm):
    class Meta:
        model = IntakeResponse
        fields = [
            *[f'q{i}' for i in range(1, 23)],
            'presenting_concern',
        ]
        labels = {
            'presenting_concern': 'What is on your mind right now? (optional)',
            **QUESTION_LABELS,
        }
        widgets = {
            **{
                f'q{i}': forms.RadioSelect(choices=LIKERT_CHOICES)
                for i in range(1, 23)
            },
            'presenting_concern': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'Share anything you would like your counselor to know about how you are feeling.',
            }),
        }

    def __init__(self, *args, **kwargs):
        explicit_initial = kwargs.get('initial') or {}
        super().__init__(*args, **kwargs)
        if not self.is_bound and self.instance._state.adding:
            for name in QUESTION_LABELS:
                if name not in explicit_initial:
                    self.initial.pop(name, None)
                    self.fields[name].initial = None

    @property
    def survey_blocks(self):
        return [
            (title, description, [self[name] for name in field_names])
            for title, description, field_names in SURVEY_BLOCKS
        ]

    @property
    def question_count(self):
        return len(QUESTION_LABELS)

    def save(self, commit=True):
        self.instance.survey_version = CURRENT_SURVEY_VERSION
        return super().save(commit=commit)
