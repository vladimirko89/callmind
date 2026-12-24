"""Settings response fields from already loaded quota/storage data, without SQL."""


def quota_fields(q):
    return {'transcription_package_price':q['package_price'],'transcription_fixed_monthly_payment':q['fixed_monthly_payment'],'transcription_price_within_limit':q['price_within_limit'],'transcription_price_over_limit':q['price_over_limit'],
                    'transcription_balance':q['balance'],'transcription_next_renewal_date':q['renewal_date'],'billing_configured':q['configured']}


def limit_usage_fields(q,st):
    return {'month_minutes':q['used'],'month_minutes_limit':q['limit'],'remaining_minutes':q['remaining'],'renewal_date':q['renewal_date'],'period_start':q['period_start'],'exhausted':q['exhausted'],'balance_exhausted':q['balance_exhausted'],'billing_configured':q['configured'],'balance':q['balance'],'price_within_limit':q['price_within_limit'],'price_over_limit':q['price_over_limit'],'package_cost':q['package_cost'],'fixed_monthly_payment':q['fixed_monthly_payment'],'storage_used_gb':st['used_gb'],'storage_limit_gb':st['limit_gb'],'storage_free_gb':st['free_gb'],'month_label':q['period_start'][5:7]+'.'+q['period_start'][:4]}


def apply_viewer_fields(out,role):
    out['viewer_role']=role
    if role=='supervisor':
        for k in ['mango_api_key','mango_api_salt','mango_login','mango_password','rostelecom_client_id','rostelecom_signing_key','rostelecom_api_url','deepseek_api_key','deepseek_model','nexara_api_key','transcriber','laarc_enabled']:
            out[k]=''
