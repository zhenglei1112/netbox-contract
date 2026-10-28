"""Type-specific billing form fields shared by rendering and validation."""


RECURRING_TYPES = ('recurring',)
STAGE_TYPES = ('milestone', 'one_time')
BILLING_RULE_TYPES = RECURRING_TYPES + STAGE_TYPES

# (applicable types, required when applicable, inactive value)
BILLING_RULE_FIELDS = {
    'billing_cycle_mode': (RECURRING_TYPES, False, 'calendar'),
    'billing_cycle': (RECURRING_TYPES, True, ''),
    'billing_direction': (RECURRING_TYPES, True, ''),
    'billing_month_offset': (RECURRING_TYPES, False, None),
    'bill_generation_day': (RECURRING_TYPES, True, None),
    'is_month_end': (RECURRING_TYPES, False, False),
    'proration_rule': (RECURRING_TYPES, True, 'actual_days'),
    'rounding_precision': (RECURRING_TYPES, True, '2'),
    'valid_from': (RECURRING_TYPES, False, None),
    'valid_to': (RECURRING_TYPES, False, None),
    'unit_price': (RECURRING_TYPES, False, None),
    'quantity': (RECURRING_TYPES, False, None),
    'receivable_date': (STAGE_TYPES, True, None),
    'amount_method': (STAGE_TYPES, False, 'recurring'),
    'fixed_amount': (STAGE_TYPES, False, None),
    'milestone_percentage': (STAGE_TYPES, False, None),
}
