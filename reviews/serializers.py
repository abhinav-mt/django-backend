from rest_framework import serializers


class ReviewActionSerializer(serializers.Serializer):
    """
    Serializer validating incoming review actions and reasons prior to row locking.
    Never exposes reporter identity or any reported_by information.
    """
    ACTION_CHOICES = ['approve', 'request_more_info', 'reject']

    action = serializers.ChoiceField(
        choices=ACTION_CHOICES,
        error_messages={
            'invalid_choice': 'Action must be one of: approve, request_more_info, reject.'
        }
    )
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )

    def validate(self, attrs):
        action = attrs.get('action')
        reason = attrs.get('reason', '')
        if action == 'reject' and not (reason or '').strip():
            raise serializers.ValidationError({
                'reason': 'A rejection reason is mandatory when action is reject.'
            })
        return attrs
