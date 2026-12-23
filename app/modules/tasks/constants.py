"""Existing task statuses and callback classification rules."""

TASK_LEGACY_ACTIVE_STATUSES=('new','planned','in_progress')

TASK_PRIMARY_STATUSES=('active',)+TASK_LEGACY_ACTIVE_STATUSES

TASK_ACTIVE_STATUSES=TASK_PRIMARY_STATUSES+('pending_confirmation','cancel_requested')

TASK_FINAL_STATUSES=('done','cancelled')

TASK_STATE_STATUSES={'action':TASK_PRIMARY_STATUSES,'review':('pending_confirmation','cancel_requested'),'closed':TASK_FINAL_STATUSES}

TASK_STATUSES={'active','pending_confirmation','cancel_requested','done','cancelled'}

CALLBACK_HARD_RULES = '''ОБЯЗАТЕЛЬНЫЕ ПРАВИЛА callback, которые имеют приоритет над остальными инструкциями:
- callback.needed=true только для конкретного обещанного действия оператора/компании повторно позвонить этому клиенту после текущего разговора;
- responsible_party — одно из operator, company, client, none;
- kind — одно из personal_callback, routine_confirmation, client_will_call, conditional_contact, autoanswer, none;
- explicit_commitment=true только при явном обязательстве, confidence от 0 до 1;
- evidence — короткая точная цитата из транскрипта, подтверждающая обязательство;
- если клиент говорит «я перезвоню/свяжусь/уточню и перезвоню», верни needed=false, responsible_party=client, kind=client_will_call;
- стандартные фразы «за день/накануне визита вам позвонят для подтверждения» не являются задачей: needed=false, kind=routine_confirmation;
- автоответчик, недозвон, голосовая почта и предложение «перезвоните позже» не являются задачей: needed=false, kind=autoanswer;
- условные формулировки без обязательства («если понадобится, позвоните») не являются задачей.'''
