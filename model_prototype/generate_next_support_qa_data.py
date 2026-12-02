"""Create isolated synthetic version-2 histories for local next-support testing."""

import argparse
import json
import os
import random
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'studentsense.settings')

from django import setup

setup()

from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone
from django.contrib.auth import get_user_model

from accounts.models import StudentProfile
from intake.constants import CURRENT_SURVEY_VERSION
from intake.models import IntakeResponse, Result
from intake.views import _generate_survey_result


DEFAULT_USER_COUNT = 10
DEFAULT_CHECKINS_PER_USER = 30
RANDOM_SEED = 20261113
USERNAME_PREFIX = 'qa_next_v2_'
SUPPORT_LEVELS = ('Low', 'Moderate', 'High')


def _responses_for_level(level, rng):
    while True:
        answers = {
            f'q{question}': rng.randint(1, 5)
            for question in range(1, 23)
        }
        response = IntakeResponse(
            survey_version=CURRENT_SURVEY_VERSION,
            **answers,
        )
        result_level, _, _, _ = _generate_survey_result(response)
        if result_level == level:
            return answers


def _support_history(user_index, checkin_count, rng):
    levels = list(SUPPORT_LEVELS) * (
        (checkin_count + len(SUPPORT_LEVELS) - 1) // len(SUPPORT_LEVELS)
    )
    levels = levels[:checkin_count]
    offset = user_index % len(SUPPORT_LEVELS)
    levels = levels[offset:] + levels[:offset]
    rng.shuffle(levels)
    return levels


def generate_qa_histories(user_count=DEFAULT_USER_COUNT, checkins_per_user=DEFAULT_CHECKINS_PER_USER):
    if user_count < 6:
        raise ValueError('At least six QA users are needed for a student-level split.')
    if checkins_per_user < 3:
        raise ValueError('Each QA user needs at least three check-ins to cover all support levels.')
    if user_count * (checkins_per_user - 1) < 30:
        raise ValueError('The generated histories must contain at least 30 transitions.')

    user_model = get_user_model()
    usernames = [
        f'{USERNAME_PREFIX}{index + 1:02d}'
        for index in range(user_count)
    ]
    if user_model.objects.filter(username__in=usernames).exists():
        raise CommandError(
            'One or more dedicated QA usernames already exist. '
            'No records were changed; choose a fresh local database or remove '
            'only previously generated QA accounts before retrying.'
        )

    rng = random.Random(RANDOM_SEED)
    now = timezone.now()
    created_results = 0
    with transaction.atomic():
        for user_index, username in enumerate(usernames):
            user = user_model.objects.create_user(
                username=username,
                email=f'{username}@example.invalid',
                password=None,
                first_name='Synthetic',
                last_name='QA',
            )
            StudentProfile.objects.create(
                user=user,
                program='Synthetic QA',
                year_level='3',
            )

            support_history = _support_history(user_index, checkins_per_user, rng)
            for checkin_index, support_level in enumerate(support_history):
                timestamp = now - timedelta(days=checkins_per_user - checkin_index - 1)
                response = IntakeResponse.objects.create(
                    student=user,
                    survey_version=CURRENT_SURVEY_VERSION,
                    **_responses_for_level(support_level, rng),
                )
                IntakeResponse.objects.filter(pk=response.pk).update(date_submitted=timestamp)
                result_level, factors, summary, _ = _generate_survey_result(response)
                if result_level != support_level:
                    raise RuntimeError('Generated questionnaire answers do not match their support label.')
                result = Result.objects.create(
                    intake_response=response,
                    stress_level=result_level,
                    factors=json.dumps(factors),
                    summary=f'{summary} Synthetic QA data; not a real student record.',
                )
                Result.objects.filter(pk=result.pk).update(created_at=timestamp)
                created_results += 1

    return {
        'qa_users': user_count,
        'checkins_per_user': checkins_per_user,
        'created_results': created_results,
        'username_prefix': USERNAME_PREFIX,
        'questionnaire_version': CURRENT_SURVEY_VERSION,
        'dates_per_user': checkins_per_user,
        'login_enabled': False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users', type=int, default=DEFAULT_USER_COUNT)
    parser.add_argument('--checkins', type=int, default=DEFAULT_CHECKINS_PER_USER)
    args = parser.parse_args()
    try:
        report = generate_qa_histories(args.users, args.checkins)
    except (CommandError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
