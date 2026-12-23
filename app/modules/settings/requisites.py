"""Organization and invoice-provider settings, validation and snapshots."""
import re
from fastapi import HTTPException
from sqlalchemy.orm import Session
from .service import getset

ORGANIZATION_SETTING_KEYS=(
    'organization_legal_name','organization_legal_address','organization_inn','organization_kpp',
    'organization_ogrn','organization_settlement_account','organization_bank_name',
    'organization_correspondent_account','organization_bik','organization_director_name',
    'organization_contract_number',
)

ORGANIZATION_REQUIRED_KEYS=tuple(key for key in ORGANIZATION_SETTING_KEYS if key!='organization_kpp')

ORGANIZATION_LABELS={
    'organization_legal_name':'Название организации','organization_legal_address':'Юридический адрес',
    'organization_inn':'ИНН','organization_kpp':'КПП','organization_ogrn':'ОГРН или ОГРНИП',
    'organization_settlement_account':'Расчётный счёт','organization_bank_name':'Банк',
    'organization_correspondent_account':'Корреспондентский счёт','organization_bik':'БИК',
    'organization_director_name':'ФИО руководителя','organization_contract_number':'Номер счёта-договора',
}

INVOICE_PROVIDER_SETTING_KEYS=(
    'invoice_provider_name','invoice_provider_short_name','invoice_provider_inn','invoice_provider_kpp',
    'invoice_provider_ogrn','invoice_provider_legal_address','invoice_provider_settlement_account',
    'invoice_provider_bank_name','invoice_provider_correspondent_account','invoice_provider_bik',
)

INVOICE_PROVIDER_REQUIRED_KEYS=tuple(key for key in INVOICE_PROVIDER_SETTING_KEYS if key!='invoice_provider_kpp')

INVOICE_PROVIDER_LABELS={
    'invoice_provider_name':'Полное наименование поставщика','invoice_provider_short_name':'Подписант поставщика',
    'invoice_provider_inn':'ИНН поставщика','invoice_provider_kpp':'КПП поставщика',
    'invoice_provider_ogrn':'ОГРН или ОГРНИП поставщика','invoice_provider_legal_address':'Юридический адрес поставщика',
    'invoice_provider_settlement_account':'Расчётный счёт поставщика','invoice_provider_bank_name':'Банк поставщика',
    'invoice_provider_correspondent_account':'Корреспондентский счёт поставщика','invoice_provider_bik':'БИК поставщика',
}

def organization_requisites(s:Session):
    return {key:getset(s,key,'').strip() for key in ORGANIZATION_SETTING_KEYS}

def _validate_organization_requisites(values,require_complete=False):
    cleaned={key:str(values.get(key,'') or '').strip() for key in ORGANIZATION_SETTING_KEYS}
    limits={'organization_legal_name':300,'organization_legal_address':500,'organization_bank_name':300,'organization_director_name':200,'organization_contract_number':80}
    for key,limit in limits.items():
        if len(cleaned[key])>limit: raise HTTPException(422,f'{ORGANIZATION_LABELS[key]}: не более {limit} символов')
    patterns={
        'organization_inn':(r'(?:\d{10}|\d{12})','ИНН должен содержать 10 или 12 цифр'),
        'organization_kpp':(r'\d{9}','КПП должен содержать 9 цифр'),
        'organization_ogrn':(r'(?:\d{13}|\d{15})','ОГРН должен содержать 13 цифр, ОГРНИП — 15 цифр'),
        'organization_settlement_account':(r'\d{20}','Расчётный счёт должен содержать 20 цифр'),
        'organization_correspondent_account':(r'\d{20}','Корреспондентский счёт должен содержать 20 цифр'),
        'organization_bik':(r'\d{9}','БИК должен содержать 9 цифр'),
    }
    for key,(pattern,message) in patterns.items():
        if cleaned[key] and not re.fullmatch(pattern,cleaned[key]): raise HTTPException(422,message)
    if cleaned['organization_contract_number'] and not re.fullmatch(r'.*\d+',cleaned['organization_contract_number']):
        raise HTTPException(422,'Номер счёта-договора должен заканчиваться цифрами, например КМ-0001')
    if require_complete:
        missing=[ORGANIZATION_LABELS[key] for key in ORGANIZATION_REQUIRED_KEYS if not cleaned[key]]
        if missing: raise HTTPException(422,'Заполните реквизиты организации: '+', '.join(missing))
    return cleaned

def organization_customer_snapshot(s:Session):
    values=_validate_organization_requisites(organization_requisites(s),require_complete=True)
    return {
        'legal_name':values['organization_legal_name'],'legal_address':values['organization_legal_address'],
        'inn':values['organization_inn'],'kpp':values['organization_kpp'],'ogrn':values['organization_ogrn'],
        'settlement_account':values['organization_settlement_account'],'bank_name':values['organization_bank_name'],
        'correspondent_account':values['organization_correspondent_account'],'bik':values['organization_bik'],
        'director_name':values['organization_director_name'],
    }

def invoice_provider_requisites(s:Session):
    defaults={'invoice_provider_name':'Исполнитель','invoice_provider_short_name':'Исполнитель'}
    return {key:getset(s,key,defaults.get(key,'')).strip() for key in INVOICE_PROVIDER_SETTING_KEYS}

def _validate_invoice_provider_requisites(values,require_complete=False):
    cleaned={key:str(values.get(key,'') or '').strip() for key in INVOICE_PROVIDER_SETTING_KEYS}
    limits={'invoice_provider_name':300,'invoice_provider_short_name':200,'invoice_provider_legal_address':500,'invoice_provider_bank_name':300}
    for key,limit in limits.items():
        if len(cleaned[key])>limit: raise HTTPException(422,f'{INVOICE_PROVIDER_LABELS[key]}: не более {limit} символов')
    patterns={
        'invoice_provider_inn':(r'(?:\d{10}|\d{12})','ИНН поставщика должен содержать 10 или 12 цифр'),
        'invoice_provider_kpp':(r'\d{9}','КПП поставщика должен содержать 9 цифр'),
        'invoice_provider_ogrn':(r'(?:\d{13}|\d{15})','ОГРН поставщика должен содержать 13 цифр, ОГРНИП — 15 цифр'),
        'invoice_provider_settlement_account':(r'\d{20}','Расчётный счёт поставщика должен содержать 20 цифр'),
        'invoice_provider_correspondent_account':(r'\d{20}','Корреспондентский счёт поставщика должен содержать 20 цифр'),
        'invoice_provider_bik':(r'\d{9}','БИК поставщика должен содержать 9 цифр'),
    }
    for key,(pattern,message) in patterns.items():
        if cleaned[key] and not re.fullmatch(pattern,cleaned[key]): raise HTTPException(422,message)
    if require_complete:
        missing=[INVOICE_PROVIDER_LABELS[key] for key in INVOICE_PROVIDER_REQUIRED_KEYS if not cleaned[key]]
        if missing: raise HTTPException(422,'Заполните реквизиты поставщика: '+', '.join(missing))
    return cleaned

def invoice_provider_snapshot(s:Session):
    values=_validate_invoice_provider_requisites(invoice_provider_requisites(s),require_complete=True)
    return {key.removeprefix('invoice_provider_'):value for key,value in values.items()}
