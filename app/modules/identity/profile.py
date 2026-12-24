"""Current user view with the existing feature and billing summaries."""
from decimal import Decimal
from sqlalchemy.orm import Session
from app.core.config import APP_VERSION
from app.modules.billing.account import transcription_quota
from app.modules.billing.money import _money
from app.modules.research.policy import research_enabled
from app.modules.reports.policy import historical_reports_enabled
from app.modules.tasks.service import tasks_enabled
from app.modules.microphones.policy import microphones_enabled
from app.modules.live_assistant.policy import live_enabled
from .models import User
from .auth import current_user
from .access import user_permissions


class IdentityProfile:
    def __init__(self, *, conversion_enabled):
        self.conversion_enabled = conversion_enabled

    def me(self,u:User=None,s:Session=None):
        result={'id':u.id,'name':u.name,'email':u.email,'role':u.role,'app_version':APP_VERSION,'permissions':user_permissions(u),
                'features':{'research':bool(research_enabled(s) and u.role in ('admin','supervisor')),
                            'conversion':self.conversion_enabled(s),'tasks':tasks_enabled(s),
                            'historical_reports':historical_reports_enabled(s),'microphones':microphones_enabled(s),
                            'live':live_enabled(s)}}
        if u.role in ('admin','supervisor'):
            quota=transcription_quota(s); balance=_money(quota['balance']); package_price=_money(quota['package_price'])
            result['billing_balance']=float(balance); result['billing_package_price']=float(package_price)
            result['billing_configured']=bool(quota['configured'])
            result['billing_low_balance']=bool(quota['configured'] and package_price>0 and balance<package_price*Decimal('0.15'))
            s.commit()
        return result
