"""Localized Telegram bot text keys and keyboard button labels (en / am)."""

from __future__ import annotations

from typing import Any

LANGUAGES = ("en", "am")
DEFAULT_LANGUAGE = "en"

COMMON_INVALID_CHOICE = "common.invalid_choice"
COMMON_UNAVAILABLE = "common.unavailable"
COMMON_SESSION_EXPIRED = "common.session_expired"
COMMON_NOT_READ = "common.not_read"

ONBOARDING_CHOOSE_LANGUAGE = "onboarding.choose_language"
ONBOARDING_PRIVACY_NOTICE = "onboarding.privacy_notice"
MENU_MAIN = "menu.main"

UPDATES_ON = "updates.on"
UPDATES_OFF = "updates.off"

STOP_UPDATES_STOPPED = "stop.updates_stopped"
STOP_STAFF = "stop.staff"

STAFF_LINKED = "staff.linked"
STAFF_ASK_ID = "staff.ask_id"
STAFF_NOT_FOUND = "staff.not_found"
STAFF_CODE_NOT_SENT = "staff.code_not_sent"

LINK_CODE_SENT = "link.code_sent"
LINK_CODE_NOT_SENT = "link.code_not_sent"
LINK_SMS_OTP = "link.sms_otp"
LINK_NOT_FOUND = "link.not_found"
LINK_NOT_OWN_CONTACT = "link.not_own_contact"
LINK_RATE_LIMITED = "link.rate_limited"
LINK_CODE_INVALID = "link.code_invalid"
LINK_CODE_EXPIRED = "link.code_expired"
LINK_LOCKED = "link.locked"
LINK_DONE = "link.done"
LINK_INVITE = "link.invite"
LINK_ASK_FARMER_ID = "link.ask_farmer_id"
LINK_ASK_CONTACT = "link.ask_contact"

BTN_LANG_EN = "btn.lang_en"
BTN_LANG_AM = "btn.lang_am"
BTN_LINK_FARMER_ID = "btn.link_farmer_id"
BTN_STAFF = "btn.staff"
BTN_UPDATES_TOGGLE = "btn.updates_toggle"
BTN_STOP_UPDATES = "btn.stop_updates"
BTN_SHARE_PHONE = "btn.share_phone"
BTN_MAIN_MENU = "btn.main_menu"

ROLE_KEYS = {
	"development_agent": "role.development_agent",
	"supervisor": "role.supervisor",
	"executive": "role.executive",
}

_PRIVACY_EN = (
	"Before we start: your privacy\n\n"
	"The OpenAgriNet telegram bot is operated by the Agricultural Transformation Institute "
	"under the auspices of the Ministry of Agriculture. The bot shares official updates for your area.\n\n"
	"Data that is stored\n"
	"• Your chosen language and a coded reference for this chat.\n"
	"• If you link your Farmer ID: your Farmer ID, your area from the farmer registry, and a coded "
	"check of your registered phone number. Your phone number itself is not stored here but is "
	"retrieved from your Farmer Profile record.\n"
	"• Whether updates are on or off.\n"
	"• For each update we send: who it went to and whether it was sent. We keep this data for 30 days.\n\n"
	"Data that is not stored\n"
	"We do not keep a history of this chat. Codes you type are used once and are not stored.\n\n"
	"Duration of data storage\n"
	"Messages you send are deleted once they are handled. Their reference numbers are kept for "
	"{log_days} days. If you press Stop updates, or block or delete this chat, your link and data "
	"are deleted after {retention_days} days. If you turn updates on again before then, we cannot "
	"guarantee that the previously shared content will remain available.\n\n"
	"Options to change choices\n"
	'You can turn updates off or on at any time with "Updates on/off". "Stop updates" ends all '
	"broadcasts and updates. We share your data only with OpenAgriNet services that need it to link "
	"you and send updates. In case of any further questions: call the Farmer Helpline (8028)."
)

_PRIVACY_AM = (
	"ከመጀመራችን በፊት፡ ስለ ግላዊነትዎ\n\n"
	"የOpenAgriNet የቴሌግራም ቦት (Telegram bot) የሚተዳደረው በግብርና ሚኒስቴር ስር በሚገኘው የግብርና ትራንስፎርሜሽን "
	"ኢንስቲትዩት (Agricultural Transformation Institute) ነው። ይህ ቦት ለእርስዎ አካባቢ የሚሆኑ ኦፊሴላዊ መረጃዎችን ያጋራል።\n\n"
	"የሚቀመጡ መረጃዎች\n"
	"• የመረጡት ቋንቋ እና ለዚህ ውይይት የተሰጠ ኮድ (coded reference)።\n"
	"• የገበሬ መለያ ቁጥርዎን (Farmer ID) ካገናኙ፡ የገበሬ መለያ ቁጥርዎ፣ በገበሬዎች መዝገብ ውስጥ የተመዘገበው አካባቢዎ፣ "
	"እና የተመዘገበ የስልክ ቁጥርዎን የሚያረጋግጥ ኮድ። የስልክ ቁጥርዎ እራሱ እዚህ አይቀመጥም፤ ነገር ግን ከገበሬ መገለጫዎ "
	"(Farmer Profile) መዝገብ ውስጥ ይወሰዳል።\n"
	"• መረጃዎችን (updates) የመቀበል አማራጭዎ (በስራ ላይ መሆኑ ወይም አለመሆኑ)።\n"
	"• የምንልከው እያንዳንዱ መረጃ፡ ለማን እንደተላከ እና መላኩን የሚያረጋግጥ መረጃ። ይህንን መረጃ ለ30 ቀናት እናቆየዋለን።\n\n"
	"የማይቀመጡ መረጃዎች\n"
	"የዚህን ውይይት ታሪክ (history) አናስቀምጥም። የሚጽፏቸው ኮዶች ለአንድ ጊዜ ብቻ ጥቅም ላይ የሚውሉ ሲሆን፣ አይቀመጡም።\n\n"
	"መረጃዎች የሚቆዩበት ጊዜ\n"
	"የሚልኳቸው መልእክቶች ከተስተናገዱ በኋላ ይሰረዛሉ። የመልእክቶቹ መለያ ቁጥሮች (reference numbers) ግን ለ{log_days} ቀናት "
	'ይቀመጣሉ። "መረጃዎችን አቁም" (Stop updates) የሚለውን ከመረጡ፣ ወይም ይህንን ውይይት ከከለከሉ (block) ወይም ከሰረዙ፣ '
	"የእርስዎ ትስስር እና መረጃ ከ{retention_days} ቀናት በኋላ ይሰረዛሉ። ከዚያ ጊዜ በፊት መረጃዎችን እንደገና ማግኘት ከጀመሩ፣ "
	"ቀደም ሲል የተጋሩ ይዘቶች አሁንም እንደሚኖሩ ዋስትና ልንሰጥ አንችልም።\n\n"
	"ምርጫዎችን የመቀየር አማራጮች\n"
	'"መረጃዎችን አብራ/አጥፋ" (Updates on/off) የሚለውን በመጠቀም በማንኛውም ጊዜ መረጃዎችን ማብራት ወይም ማጥፋት ይችላሉ። '
	'"መረጃዎችን አቁም" (Stop updates) የሚለው አማራጭ ሁሉንም አይነት መረጃዎች እና መልእክቶች ያስቆማል። መረጃዎን የምናጋራው '
	"እርስዎን ለማገናኘት እና መረጃዎችን ለመላክ ለሚያስፈልጉ የOpenAgriNet አገልግሎቶች ብቻ ነው። ተጨማሪ ጥያቄዎች ካሉዎት፡ "
	"የገበሬዎች የእርዳታ መስመርን (Farmer Helpline) በስልክ ቁጥር 8028 ያግኙ።"
)

TEXTS: dict[str, dict[str, str]] = {
	COMMON_INVALID_CHOICE: {
		"en": "Please choose one of the options below.",
		"am": "[am] common.invalid_choice",
	},
	COMMON_UNAVAILABLE: {
		"en": "This information is not available right now. Please try again later.",
		"am": "[am] common.unavailable",
	},
	COMMON_SESSION_EXPIRED: {
		"en": "We have returned you to the Main menu.",
		"am": "[am] common.session_expired",
	},
	COMMON_NOT_READ: {
		"en": "Messages here are not read or answered. Please use the buttons below.",
		"am": "[am] common.not_read",
	},
	ONBOARDING_CHOOSE_LANGUAGE: {
		"en": "Welcome to OpenAgriNet. Please choose your language.",
		"am": "[am] onboarding.choose_language",
	},
	ONBOARDING_PRIVACY_NOTICE: {"en": _PRIVACY_EN, "am": _PRIVACY_AM},
	MENU_MAIN: {"en": "What would you like to do?", "am": "[am] menu.main"},
	UPDATES_ON: {"en": "Updates are on.", "am": "[am] updates.on"},
	UPDATES_OFF: {
		"en": "Updates are off. You can turn them on again in the Main menu.",
		"am": "[am] updates.off",
	},
	STOP_UPDATES_STOPPED: {
		"en": (
			"You will get no more updates here. If you do not turn updates on again, "
			"your link and data are deleted after {retention_days} days. Send /start to come back."
		),
		"am": "[am] stop.updates_stopped",
	},
	STOP_STAFF: {
		"en": "Your work messages stay on. Your supervisor or the DA app can unlink this account.",
		"am": "[am] stop.staff",
	},
	STAFF_ASK_ID: {"en": "Please type your DA ID.", "am": "[am] staff.ask_id"},
	STAFF_LINKED: {"en": "You are linked as {role_name}.", "am": "[am] staff.linked"},
	STAFF_NOT_FOUND: {
		"en": "We could not link this DA ID. Please contact your supervisor.",
		"am": "[am] staff.not_found",
	},
	STAFF_CODE_NOT_SENT: {
		"en": "We couldn't send a code to your registered number. Please contact your supervisor.",
		"am": "ወደ ተመዘገበው ስልክ ቁጥርዎ ኮድ መላክ አልቻልንም። እባክዎ ተቆጣጣሪዎን ያነጋግሩ።",
	},
	LINK_CODE_NOT_SENT: {
		"en": "We couldn't send a code to your registered number. Please contact your Development Agent.",
		"am": "ወደ ተመዘገበው ስልክ ቁጥርዎ ኮድ መላክ አልቻልንም። እባክዎ የልማት ወኪልዎን ያነጋግሩ።",
	},
	LINK_SMS_OTP: {
		"en": "Your OpenAgriNet linking code is {code}. It expires in {minutes} minutes.",
		"am": "[am] link.sms_otp",
	},
	LINK_ASK_FARMER_ID: {"en": "Please type your Farmer ID.", "am": "[am] link.ask_farmer_id"},
	LINK_ASK_CONTACT: {
		"en": "Please tap Share my phone number.",
		"am": "[am] link.ask_contact",
	},
	LINK_CODE_SENT: {
		"en": "We sent a code by SMS to your registered phone ending in {masked_phone}. Please type it here.",
		"am": "[am] link.code_sent",
	},
	LINK_NOT_FOUND: {
		"en": "We could not link this Farmer ID. Please visit your kebele office.",
		"am": "[am] link.not_found",
	},
	LINK_NOT_OWN_CONTACT: {
		"en": "Please share your own phone number using the button.",
		"am": "[am] link.not_own_contact",
	},
	LINK_RATE_LIMITED: {
		"en": "Too many codes were requested. Please try again later.",
		"am": "[am] link.rate_limited",
	},
	LINK_CODE_INVALID: {"en": "That code is not correct. Please try again.", "am": "[am] link.code_invalid"},
	LINK_CODE_EXPIRED: {"en": "That code has expired. Please start again.", "am": "[am] link.code_expired"},
	LINK_LOCKED: {
		"en": "Linking is paused for one hour after too many wrong codes.",
		"am": "[am] link.locked",
	},
	LINK_DONE: {
		"en": "Your Farmer ID is linked. You will receive official updates for your area.",
		"am": "[am] link.done",
	},
	LINK_INVITE: {
		"en": "Link your Farmer ID to turn on updates.",
		"am": "[am] link.invite",
	},
	BTN_LANG_EN: {"en": "English", "am": "English"},
	BTN_LANG_AM: {"en": "አማርኛ", "am": "አማርኛ"},
	BTN_LINK_FARMER_ID: {"en": "Link my Farmer ID", "am": "[am] btn.link_farmer_id"},
	BTN_STAFF: {"en": "I am OAN staff", "am": "[am] btn.staff"},
	BTN_UPDATES_TOGGLE: {"en": "Updates on/off", "am": "መረጃዎችን አብራ/አጥፋ"},
	BTN_STOP_UPDATES: {"en": "Stop updates", "am": "መረጃዎችን አቁም"},
	BTN_SHARE_PHONE: {"en": "Share my phone number", "am": "[am] btn.share_phone"},
	BTN_MAIN_MENU: {"en": "Main menu", "am": "[am] btn.main_menu"},
	"role.development_agent": {"en": "Development Agent", "am": "[am] role.development_agent"},
	"role.supervisor": {"en": "Woreda Supervisor", "am": "[am] role.supervisor"},
	"role.executive": {"en": "Executive", "am": "[am] role.executive"},
}


def render(key: str, language: str | None = None, params: dict[str, Any] | None = None) -> str:
	"""The wording of a text key in ``language``, with its parameters filled in.

	A parameter that is itself a text key is rendered in the same language."""
	from oan_campaigns.bot import templates

	lang = language if language in LANGUAGES else DEFAULT_LANGUAGE
	resolved = {
		k: templates.stored(v, lang) if isinstance(v, str) and v in TEXTS else v
		for k, v in (params or {}).items()
	}
	return templates.stored(key, lang, resolved)


def labels(key: str) -> set[str]:
	"""All labels a button may have been sent with: the stored wording and the built-in one."""
	return {render(key, language) for language in LANGUAGES} | set(TEXTS[key].values())
