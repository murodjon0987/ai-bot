from aiogram.fsm.state import State, StatesGroup

class UserStates(StatesGroup):
    waiting_for_phone = State()
    waiting_for_ai_support = State()
    choosing_3x4_mode = State()
    choosing_suit_consent = State()
    choosing_suit_gender = State()
    choosing_suit_item = State()
    choosing_3x4_bg = State()
    waiting_for_3x4_photo = State()
    waiting_for_pro_photo = State()
    waiting_for_portrait_photo = State()

class PaymentStates(StatesGroup):
    waiting_for_receipt = State()

class AdminStates(StatesGroup):
    waiting_for_broadcast = State()
    waiting_for_card_info = State()
    waiting_for_manual_credit = State()


class InviteStates(StatesGroup):
    step_1_event_type = State()
    step_2_names = State()
    step_2_second_name = State()
    step_3_on_behalf = State()
    step_3_parent_names = State()
    step_4_date = State()
    step_4_date_confirm = State()
    step_5_time = State()
    step_5_gathering_time = State()
    step_6_venue = State()
    step_7_address = State()
    step_8_map_url = State()
    step_9_phone = State()
    step_10_text = State()
    step_10_custom_text = State()
    choosing_template = State()
    choosing_sizes = State()
    editing_field = State()
