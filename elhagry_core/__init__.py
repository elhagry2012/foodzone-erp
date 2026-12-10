# -*- coding: utf-8 -*-
"""
elhagry_core — المحرك المحاسبي لنظام الحاجري المالي (بدون أي واجهة).

الوحدات:
    engine    المحرك الأساسي: قاعدة البيانات، الدورة المستندية، المخزون، الشركاء، التقارير، PDF/Excel
    ledger    الترحيل الآلي لكل المستندات إلى دفتر الأستاذ العام + ميزان المراجعة الشامل والميزانية العمومية
    credit    الحد الائتماني للعملاء (تنبيه / منع البيع الآجل)
    planning  توقع التدفق النقدي، الموازنة التقديرية مقابل الفعلي، عمولات المناديب
    controls  الأدوار والصلاحيات، مرفقات استلام المخزن، تسوية الدفعات المقدمة، تقرير الفواتير المفتوحة
    hansa_import  مستورد HansaWorld (العملاء، الموردون، حركات وتكلفة الأصناف) + تقرير المطابقة
    ifrs      القوائم المالية الخمس وفق IFRS / IAS (المركز المالي، الدخل، التدفقات، حقوق الملكية، الإيضاحات)
    audit     سجل التدقيق والرقابة الداخلية (غير قابل للتعديل أو الحذف)

الاستخدام:
    import elhagry_core as F
    F.init_db(); F.run_report("gl_tb", {...})
"""
from .engine import *  # noqa: F401,F403
from . import engine  # noqa: F401
from .ledger import *  # noqa: F401,F403
from .credit import *  # noqa: F401,F403
from .planning import *  # noqa: F401,F403
from .controls import *  # noqa: F401,F403
from .ifrs import (ifrs_statements, statement_report, ifrs_map, STATEMENTS, STATEMENT_INFO,  # noqa: F401
                   IFRS_MAP_SETTING)   # القوائم المالية الخمس (IFRS / IAS)
from . import ifrs  # noqa: F401
from .services import (expense_accounts, service_accounts, create_service_order, service_orders, service_lines,  # noqa: F401
                       save_service_invoice, SERVICE, SERVICE_SOURCE)   # فواتير الخدمات من الموردين
from . import services  # noqa: F401
from .debts import party_debts, rep_party_debts, PTYPES  # noqa: F401   تقرير مديونية العملاء والموردين
from .ifrs import zakat_provision  # noqa: F401
from . import debts  # noqa: F401
from . import insights  # noqa: F401   (تفاصيل المصروفات والحركات، أفضل عميل/مورد/صنف، الأصناف الراكدة)
from . import hansa_import  # noqa: F401   (مستورد HansaWorld: جداول الترحيل + تقرير المطابقة)
from .pl_compare import (preview_pl_reference, import_pl_reference_compare, list_pl_compare_refs,  # noqa: F401
                         remove_pl_compare_ref, compare_report as pl_compare_report)   # مرجع P&L للمقارنة فقط
from . import pl_compare  # noqa: F401
from .operations import *  # noqa: F401,F403   (التعديل المباشر، المرتجعات، الجرد، إغلاق الخزينة، إلغاء الإشعارات)
from . import operations  # noqa: F401
from .assets import (add_asset, asset_accounts, asset_plan, asset_reconciliation, asset_source,  # noqa: F401
                     bridge_asset_balances, default_life, depreciation_schedule, find_ledger_file, get_asset, list_assets,
                     pull_hw_assets, run_depreciation, set_asset_status, update_asset,
                     cap_threshold, set_cap_threshold)   # الأصول الثابتة والإهلاك
from . import assets  # noqa: F401
from .audit import *  # noqa: F401,F403   (آخر وحدة: مشغلات التدقيق تُنشأ بعد كل الجداول)
from . import audit, ledger, credit, planning, controls  # noqa: F401

# إعدادات تتغير وقت التشغيل (مسار قاعدة البيانات في الاختبارات، رسالة الترحيل، الخط): لا تُنسخ في الحزمة
# حتى تُقرأ دائماً حية من المحرك عبر __getattr__ (مثل F.DB_FILE).
_LIVE = ("DB_FILE", "BACKUP_DIR", "DATA_DIR", "MIGRATION_NOTE", "FONT_NAME")
for _n in _LIVE:
    globals().pop(_n, None)


def __getattr__(name):
    """الأسماء الداخلية (التي تبدأ بـ _) والقيم الحية للمحرك تُقرأ منه مباشرة."""
    for mod in (engine, ledger, credit, planning, controls, audit):
        if hasattr(mod, name):
            return getattr(mod, name)
    raise AttributeError(name)
