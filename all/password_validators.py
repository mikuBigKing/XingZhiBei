from django.contrib.auth.password_validation import MinimumLengthValidator
from django.core.exceptions import ValidationError


class ChineseMinimumLengthValidator(MinimumLengthValidator):
    """Django 默认最短长度校验在 zh-hans 下仍可能回退英文，这里固定为中文。"""

    def validate(self, password, user=None):
        if len(password) < self.min_length:
            raise ValidationError(
                '密码长度太短，至少需要 %(min_length)d 个字符。'
                % {'min_length': self.min_length},
                code='password_too_short',
            )

    def get_help_text(self):
        return '您的密码必须包含至少 %(min_length)d 个字符。' % {
            'min_length': self.min_length
        }
