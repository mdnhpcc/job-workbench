export const SCORE_LABELS: Record<string, string> = {
  core_responsibility_match: '核心职责匹配',
  transferable_capability: '可迁移能力',
  hard_requirements_match: '硬性资格匹配',
  tools_industry_match: '工具与行业匹配',
}

export const SCORE_LABELS_WITH_MAX: Record<string, string> = {
  core_responsibility_match: '核心职责匹配（满分45）',
  transferable_capability: '可迁移能力（满分25）',
  hard_requirements_match: '硬性资格匹配（满分15）',
  tools_industry_match: '工具与行业匹配（满分15）',
}

export const SCORE_MAX_VALUES: Record<string, number> = {
  core_responsibility_match: 45,
  transferable_capability: 25,
  hard_requirements_match: 15,
  tools_industry_match: 15,
}

export const WORK_SCHEDULE_LABELS: Record<string, string> = {
  double_day_off: '双休',
  single_day_off: '单休',
  alternate_weekends: '大小周',
  unknown: '未说明',
}

export const INSURANCE_LABELS: Record<string, string> = {
  full: '五险一金',
  social_insurance_only: '仅五险',
  conditional: '有条件缴纳',
  absent: '无五险一金',
  unknown: '未说明',
}

export const BOTTOM_LINE_STATUS_LABELS: Record<string, string> = {
  clear: '通过',
  hit: '触发底线',
  violated: '触发底线',
  unknown: '未说明',
}

export const JOB_AVAILABILITY_LABELS: Record<string, string> = {
  active: '在招',
  paused: '已暂停',
  closed: '已关闭',
}

export const BATCH_STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  running: '精筛中',
  completed: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

export const REVIEW_ITEM_STATUS_LABELS: Record<string, string> = {
  pending: '等待中',
  running: '精筛中',
  success: '成功',
  early_exit: '预筛淘汰',
  failed: '失败',
}

export const BONUS_STATUS_LABELS: Record<string, string> = {
  match: '符合',
  mismatch: '不符合',
  unknown: '未说明',
}

export const EARLY_EXIT_TYPE_LABELS: Record<string, string> = {
  empty_jd: '极简空壳 JD',
  non_target_direction: '非目标岗位方向',
}

export const COLLECTION_STATUS_LABELS: Record<string, string> = {
  pending: '待开始',
  running: '采集中',
  paused: '已暂停',
  interrupted: '已中断',
  completed: '已完成',
  failed: '已失败',
  skipped: '已跳过',
}

export const PREFILTER_REASON_LABELS: Record<string, string> = {
  company_blacklisted: '公司黑名单',
  city_rejected: '城市不匹配',
  type_rejected: '用工类型不匹配',
  salary_rejected: '薪资不符合',
  headhunter_rejected: '猎头/代招',
  daily_or_hourly_rejected: '日结/时薪',
  inactive_hr_rejected: '长期不活跃（僵尸岗）',
  irrelevant_title_rejected: '标题与关键词不相关',
  detail_filtered: '详情二次过滤跳过',
  unavailable_previously: '历史已标记不可用（停招/登录墙/越界）',
  kept_unknown_or_eligible: '通过初筛',
}

export const RUNTIME_MODE_LABELS: Record<string, string> = {
  production: '正式模式',
  fixture: '本地夹具模式',
  disabled: '已禁用',
}

export const EMPLOYMENT_LABELS: Record<string, string> = {
  full_time: '全职',
  part_time: '兼职',
  internship: '实习',
}

export const MATERIAL_REQUEST_KIND_LABELS: Record<string, string> = {
  both: '定制简历 + 招呼语',
  resume: '仅定制简历',
  greeting: '仅招呼语',
}

export const MATERIAL_STATUS_LABELS: Record<string, string> = {
  pending: '排队中',
  running: '生成中',
  completed: '已完成',
  partial: '部分完成',
  failed: '失败',
  interrupted: '已中断',
  skipped: '无需生成',
  success: '已完成',
}

export const AUTO_GREETING_STATUS_LABELS: Record<string, string> = {
  running: '生成中',
  completed: '已完成',
  stopped: '已暂停',
  failed: '失败',
  disabled: '已关闭',
  cancelled: '已取消',
}

export const MATERIAL_ERROR_LABELS: Record<string, string> = {
  GREETING_URL_FORBIDDEN: '招呼语不能包含网址或链接。',
  GREETING_CONTACT_FORBIDDEN: '招呼语不能包含手机号、邮箱、微信或 QQ 等联系方式。',
  GREETING_FORBIDDEN_PHRASE: '招呼语包含禁用套话或禁止表述。',
  GREETING_SENTENCE_LIMIT: '招呼语最多 4 句短句，请精简后重试。',
  GREETING_LENGTH_INVALID: '招呼语长度超出限制（最多 180 字），请精简后重试。',
  GREETING_EVIDENCE_TEXT_MISSING: '招呼语正文未体现所引用经历的真实内容，请调整后重试。',
  GREETING_EXPLICIT_CONTRADICTION: '招呼语包含资料中未提及的精通或年限宣称，请核实后重试。',
  GREETING_SCHEMA_INVALID: '招呼语输出格式不符合要求，请重试。',
  GREETING_OUTPUT_INVALID: '招呼语输出不符合格式或内容要求。',
  GREETING_EVIDENCE_INVALID: '招呼语引用了未匹配到的候选人证据。',
  GREETING_EVIDENCE_REQUIRED: '招呼语至少需要关联一条候选人证据。',
  GREETING_EMPTY: '招呼语不能为空。',
  CLOSED_SCHEMA_VIOLATION: '模型输出结构不符合契约要求，请重试。',
  INVALID_JSON: '模型返回内容不是合法 JSON，请重试。',
  DUPLICATE_JSON_KEY: '模型返回 JSON 含重复键，请重试。',
  MATERIAL_CORRECTION_REQUEST_FAILED: '格式纠错重试请求失败，请稍后重试。',
  MODEL_CONTENT_FILTER: '请求触发模型内容安全过滤，请调整后重试。',
  MODEL_REQUEST_FAILED: '模型服务请求失败，请稍后重试。',
  MODEL_HTTP_FAILED: '模型服务返回临时错误，请稍后重试。',
  MODEL_HTTP_ERROR: '模型接口返回异常状态码，请检查服务商与模型配置。',
  MODEL_INVALID_REQUEST: '模型请求参数或配置无效，请检查服务商地址与模型名称。',
  MODEL_CONNECTION_FAILED: '无法连接模型接口，请检查接口地址、本机网络或代理设置。',
  MODEL_BAD_JSON: '模型未返回合法 JSON 内容，请重试或更换模型。',
  MODEL_EMPTY_RESULT: '模型返回了空内容，请稍后重试。',
  MODEL_FINISH_LENGTH: '模型输出因长度上限被截断，请稍后重试。',
  MODEL_FINISH_NOT_STOP: '模型生成异常中止，请稍后重试。',
  MODEL_INSUFFICIENT_RESOURCE: '模型服务当前资源紧张，请稍后重试。',
  MODEL_UNKNOWN_ERROR: '模型调用发生未知异常，请检查配置后重试。',
  MODEL_TIMEOUT: '模型调用超时，请稍后重试。',
  MODEL_RATE_LIMITED: '模型接口触发限流，请稍后重试。',
  MODEL_AUTH_FAILED: '模型 API Key 鉴权失败，请检查设置。',
  MODEL_BALANCE_INSUFFICIENT: '模型账户余额不足，请检查账户状态。',
  MODEL_BAD_REQUEST: '模型请求参数异常，请重试。',
  MODEL_KEY_UNAVAILABLE: '请先在本地保存模型 API Key。',
  INVALID_API_KEY: '模型 API Key 格式无效或为空白字符，请输入有效的密钥。',
  LOCAL_REFLOW_FAILED: '本地排版重排失败，请调整参数或稍后重试。',
  MATERIAL_GENERATION_FAILED: '定制材料生成失败，请稍后重试。',
  GREETING_CORRECTION_REQUEST_FAILED: '招呼语格式纠错重试失败，请稍后重试。',
  BOSS_LIST_PARSE_FAILED: 'BOSS 列表页面解析失败，请确认页面正常加载后重试。',
  REAL_PLATFORM_NOT_AUTHORIZED: '真实平台操作尚未授权，已安全阻止。',
  IPC_PROTOCOL_ERROR: '连接器通信协议异常，请重启采集或联系排查。',
  CDP_DISCONNECTED: '与本地 Chrome 调试口连接已断开，请确认专用 Chrome 窗口仍在运行。',
  zhilian_split_context_missing: '智联招聘双栏详情上下文缺失，请重试或切换列表刷新。',
  MODEL_PROVIDER_INVALID: '不支持的模型服务商预设，请从列表中重新选择。',
  MODEL_BASE_URL_REQUIRED: '请输入模型接口地址（Base URL）。',
  MODEL_BASE_URL_TOO_LONG: '模型接口地址长度不能超过 500 个字符。',
  MODEL_BASE_URL_INVALID: '模型接口地址格式无效，请检查后重试。',
  MODEL_BASE_URL_HTTPS_REQUIRED: '非本机回环的模型接口必须使用 https:// 协议。',
  MODEL_BASE_URL_PRIVATE_HOST: '出于安全限制，不允许指向内网、保留或单段主机地址，仅允许公网 HTTPS 或本机回环地址。',
  MODEL_NAME_REQUIRED: '请输入或选择模型名称（Model ID）。',
  MODEL_NAME_TOO_LONG: '模型名称长度不能超过 160 个字符。',
  MODEL_NAME_INVALID: '模型名称不能包含空白字符或控制字符。',
  MODEL_PROVIDER_STORE_UNAVAILABLE: '模型服务商配置存储未初始化。',
  INVALID_MODEL_CONFIG: '模型服务商配置参数无效，请检查后重试。',
  MODEL_MODE_DISABLED: '模型适配器已禁用。',
  MODEL_MODE_MISMATCH: '当前运行模式与请求模式不一致。',
  CONSECUTIVE_TRANSIENT_FAILURES: '连续瞬时调用失败已触发熔断暂停。',
  BATCH_CIRCUIT_BROKEN: '批次因熔断机制已暂停。',
  BATCH_STOPPED: '精筛批次已手动停止。',
  AUTO_GREETING_FAILED: '阶段二自动生成招呼语执行异常。',
  MATERIAL_INPUT_INCOMPLETE: '候选人资料、求职偏好、简历选择或岗位详情尚不完整，请先前往「候选人资料 → 简历选择」确认并保存后再生成。',
  DISPLAY_COUNTS_NOT_CONFIRMED: '请先前往「候选人资料 → 简历选择」确认工作经历/项目经历显示数量并保存。',
  TECH_STACK_SELECTION_REQUIRED: '请先前往「候选人资料 → 简历选择」确认项目核心技术栈标签并保存。',
  RESUME_SELECTION_INVALID: '简历选材未通过契约校验，请重试。',
  RESUME_OUTPUT_INVALID: '简历选材输出格式不符合契约，请重试。',
  RESUME_SCHEMA_INVALID: '简历选材输出格式不符合契约，请重试。',
  PARENT_GREETING_MISSING: '前置打招呼语版本不存在，请刷新后重试。',
  RESUME_VERSION_REQUIRED_FOR_IMAGES: '附带简历页图发送时必须指定定制简历版本。',
  VERSION_PAIR_NOT_READY: '招呼语或简历版本尚未就绪，请先核对后再试。',
  MATERIAL_VERSION_CHANGED: '材料已有更新版本，请刷新页面后重新选择。',
  VERSION_JOB_MISMATCH: '所选材料不属于当前岗位。',
  APPROVAL_INPUT_INVALID: '发送审批参数无效。',
  PLATFORM_SEND_UNSUPPORTED: '当前岗位暂不支持通过连接器发送（非 BOSS 平台、手动占位岗位或缺少有效原帖链接），请复制招呼语后前往原平台人工投递。',
  VERSION_PAIR_ALREADY_SENT: '该组合版本已发送成功，系统阻止重复发送。',
  JOB_MATERIAL_REQUEST_ACTIVE: '当前岗位已有正在进行的生成或重排任务，请等待完成后再试。',
  RENDER_BROWSER_UNAVAILABLE: '未检测到可用的本机 Chrome 或 Edge 浏览器，请安装 Google Chrome 或 Microsoft Edge 后重试。',
  VISUAL_MASTER_FONT_UNAVAILABLE: '未检测到系统所需中文字体，请确认系统字体可用或切换其他简历模板后重试。',
  TEMPLATE_PLACEHOLDER_INVALID: '简历模板格式异常，无法完成渲染。',
  TEMPLATE_RESOURCE_BLOCKED: '简历模板包含受限外部资源，已安全阻断渲染。',
  INVALID_RESUME_THEME: '所选简历模板主题不受支持，请重新选择。',
  INVALID_RESUME_DEFAULTS: '默认排版参数超出允许范围（字号 11.0–15.0px，行距 1.22–1.65，页边距 8–22mm）。',
  RESUME_DEFAULTS_STORE_UNAVAILABLE: '默认简历配置存储未初始化。',
  PDF_INSPECTION_FAILED: '定制简历 PDF 校验失败，请重试。',
  PDF_NOT_A4: '生成的简历页面尺寸不符合 A4 规范，请调整版面后重试。',
  PAGE_LIMIT_EXCEEDED: '当前版面设置超出两页上限，请调小字号、行距或页边距后重试。',
  PNG_RENDER_FAILED: '定制简历预览图生成失败，请重试。',
  PNG_PAGE_COUNT_MISMATCH: '定制简历页数与预览图数量不一致，请重试。',
  ARTIFACT_INTEGRITY_FAILED: '定制简历产物完整性校验未通过，请重新生成。',
  RESUME_VERSION_CONFLICT: '当前简历已有更新版本，请刷新后再试。',
  MATERIAL_CONTRACT_VERSION_DRIFT: '材料生成契约版本已更新，请重新发起定制简历请求。',
  PROCESS_RESTARTED: '服务重启导致任务中断，请重新发起或继续。',
  REVIEW_BATCH_EXECUTION_FAILED: '精筛批次执行异常中断。',
  ITEM_ATTEMPT_LIMIT_REACHED: '单条任务已达最大重试次数。',
  JOB_NOT_ACTIVE: '当前岗位未处于在招状态且非沟通中/可面试/已拿 Offer 跟进状态，暂不可生成材料或准备面试。',
  INTERVIEW_SETTINGS_INVALID: '模拟面试轮次、模式、追问强度或时长参数无效，请核对后重试。',
  INTERVIEW_ROUND_NAME_REQUIRED: '请填写面试轮次名称（如技术一面、HR面）。',
  INTERVIEW_FACTS_MISSING: '尚未保存候选人事实库，请先前往「候选人资料」保存后再准备面试。',
  INTERVIEW_JD_VERSION_INVALID: '该岗位尚无可用的职位详情或准备缓存，请先刷新岗位详情后再试。',
  INTERVIEW_FACTS_DRIFT: '候选人事实库完整性校验异常，请重新保存候选人资料后再试。',
  INTERVIEW_JD_HASH_DRIFT: '岗位 JD 快照校验异常，请刷新岗位详情后再试。',
  INTERVIEW_PREPARATION_DRIFT: '岗位准备缓存校验异常，请刷新岗位详情后再试。',
  INTERVIEW_PREPARATION_VERSION_DRIFT: '岗位准备缓存版本已过期，请刷新岗位详情后再试。',
  RESUME_JOB_OR_STATUS_INVALID: '所选简历版本不属于当前岗位或未处于可用状态，请刷新后重试。',
  RESUME_BINDING_NOT_ALLOWED_FOR_STATUS: '当前跟进状态不支持绑定投递简历版本。',
  RESUME_VERSION_INVALID_FOR_JOB: '所选定制简历版本不属于当前岗位或尚未生成成功，请刷新后重试。',
  INVALID_WORKSPACE_MODE: '工作台模式开关参数无效，仅支持开启或关闭。',
  WORKSPACE_MODE_STORE_UNAVAILABLE: '工作台模式配置存储未初始化。',
  UNSAFE_EXPORT_PATH: '导出文件路径不在安全目录内，已阻止打开文件夹。',
  RESUME_ARTIFACT_MISSING: '未找到该版本的 PDF 导出文件，请先重新生成或导出简历。',
  JD_TEXT_TOO_SHORT: '粘贴的岗位 JD 内容过短（至少需要 20 个字），请补充完整职责或要求。',
  JD_TEXT_TOO_LONG: '粘贴的岗位 JD 内容超出上限（最多 50000 字），请精简后重试。',
  SOURCE_URL_TOO_LONG: '原帖链接长度不能超过 2000 个字符。',
  INVALID_SOURCE_URL: '原帖链接格式无效，请输入有效的 http:// 或 https:// 网址。',
  UNSUPPORTED_PLATFORM: '暂不支持该平台标识，请留空由系统自动识别。',
  EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE: '检测到相同原帖链接的已有岗位，不支持强制新建重复记录，请选择复用已有岗位或更新详情。',
  TARGET_JOB_MISMATCH: '指定的目标岗位不在当前重复匹配列表中，请刷新后重试。',
  TARGET_JOB_REQUIRED: '当前未匹配到重复岗位，执行复用或更新详情时必须指定有效的目标岗位。',
  TARGET_JOB_NOT_FOUND: '指定的目标岗位不存在，请刷新后重试。',
  PREPARATION_CACHE_CONFLICT: '该岗位的共享职位描述缓存存在冲突，请刷新后重试。',
  CLEANED_JD_INSUFFICIENT: '粘贴的 JD 有效正文内容不足，请粘贴完整的岗位职责或任职要求后再试。',
  REDACTION_RETENTION_FAILED: '粘贴的 JD 脱敏后有效内容不足，请补充完整岗位正文后重试。',
  PRIVACY_REMAINS: '粘贴的 JD 含有未能脱敏的敏感联系方式，请清理后重试。',
  SOURCE_METADATA_DRIFT: '原岗位元数据校验不一致，请核对后重试。',
  JOB_CLOSED: '粘贴的 JD 内容显示该岗位已关闭或失效，请核对后重试。',
}

export const SEND_ERROR_LABELS: Record<string, string> = {
  JOB_CLOSED: '岗位已停招/下架，已自动关闭',
  HR_ALREADY_CONTACTED_OTHER_JOB:
    '已与该 HR 沟通其他岗位，切换职位会通知对方，为避免重复打扰已自动跳过（如需沟通此新岗位，请前往 BOSS 手动确认）',
  PRESET_GREETING_POPUP_BLOCKED:
    '检测到 BOSS 默认自动打招呼弹窗，已暂停整批。请先在 BOSS 账号设置中关闭“自动/预设打招呼”后再继续',
  OUTSIDE_SEND_WINDOW: '当前不在允许发送时段内，已暂停执行',
  DAILY_SEND_LIMIT_REACHED: '已达今日发送上限，请明日再试或调整每日上限',
  EXISTING_MESSAGE_PENDING_OR_FAILED: '会话中已有待确认或失败的同类消息，请先人工核对',
  SEND_NOT_STABLE: '消息发送后状态未稳定，请人工核对会话记录',
  SEND_REJECTED_AFTER_CLICK: '点击发送后平台返回失败，请人工核对会话记录',
  SEND_CONFIRMATION_UNKNOWN: '发送结果未能确认，请人工核对会话记录',
  CONTACT_BUTTON_MISSING: '未找到“立即沟通/继续沟通”按钮，请检查页面状态',
  CHAT_TARGET_MISMATCH: '打开的聊天窗口与目标岗位不匹配',
  SEND_BUTTON_DISABLED: '发送按钮不可用或被禁用',
  STARTCHAT_REDIRECT_UNAVAILABLE: '首次沟通弹窗暂不支持直接发送图片，请先发送文字或手动开启会话',
  CHAT_NAVIGATION_TIMEOUT: '点击沟通后未能进入聊天界面',
  USER_CANCELLED: '用户已取消',
  STEP_FAILED: '发送步骤执行失败',
  OUTCOME_UNKNOWN: '发送结果未知，请先人工核对对应会话记录',
  PROCESS_RESTARTED: '服务重启导致发送中断，请核对后继续',
  SEND_MODE_DISABLED: '发送适配器已禁用',
  CDP_URL_REQUIRED: '请先配置本地 Chrome CDP 地址',
  LOOPBACK_CDP_REQUIRED: '仅支持本机回环 Chrome CDP 地址',
  SEND_TARGET_INVALID: '目标岗位链接或发送类型无效',
  PLATFORM_SEND_UNSUPPORTED: '当前岗位暂不支持通过连接器发送（非 BOSS 平台、手动占位岗位或缺少有效原帖链接），请复制招呼语后前往原平台人工投递。',
  CDP_CONTEXT_MISSING: '未检测到本地 Chrome 浏览器上下文',
  IMAGE_MISSING: '简历页图文件缺失或格式无效',
  IMAGE_INPUT_MISSING: '未找到聊天窗口的图片上传控件',
  MESSAGE_INPUT_MISSING: '未找到聊天输入框',
  MESSAGE_READBACK_MISMATCH: '输入框写入校验不一致',
  BOSS_ACTION_FAILED: 'BOSS 页面操作执行失败',
  CHROME_CDP_UNREACHABLE: '无法连接本地 Chrome 调试口，请确认已用调试端口启动专用 Chrome 并登录 BOSS 直聘',
  CHROME_CDP_DISCONNECTED: '与本地 Chrome 调试口连接已断开，请确认专用 Chrome 正常运行后重试',
  CDP_DISCONNECTED: '与本地 Chrome 调试口连接已断开，请确认专用 Chrome 窗口仍在运行。',
  IPC_PROTOCOL_ERROR: '连接器通信协议异常，请重启采集或联系排查。',
  REAL_PLATFORM_NOT_AUTHORIZED: '真实平台操作尚未授权，已安全阻止。',
  BOSS_LIST_PARSE_FAILED: 'BOSS 列表页面解析失败，请确认页面正常加载后重试。',
  PRESET_GREETING_SKIPPED_IMAGE: '已发出 BOSS 默认招呼语，跳过简历页图',
  BOSS_PAGE_TIMEOUT: 'BOSS 页面加载或元素响应超时，请检查网络或浏览器状态后重试',
  NODE_ENVIRONMENT_INVALID: '未检测到可用的 Node.js 22+ 运行环境，请安装 Node.js 22 或更高版本后重试',
  NODE_VERSION_UNSUPPORTED: '当前本机 Node.js 版本过低（需 22 及以上并支持原生 WebSocket），请升级 Node.js 22+ 后重试',
  NODE_HASH_MISMATCH: '项目内置 Node.js 完整性校验未通过，已安全阻断执行',
  NODE_MANIFEST_INVALID: '项目环境清单中的 Node.js 配置异常，已安全阻断执行',
  captcha: '检测到验证码或安全验证，已暂停批次',
  rate_limit: '检测到平台频率限制或当日沟通上限，已暂停批次',
  login_required: 'BOSS 登录态失效，请重新登录后再继续',
  account_abnormal: '检测到账号异常或受限提示，已暂停批次',
  RISK_COOLDOWN_ACTIVE: '账号风控冷却中，已暂停发送，请等待冷却结束或确认安全后手动解除',
  RESUME_BINDING_NOT_ALLOWED_FOR_STATUS: '当前跟进状态不支持绑定投递简历版本。',
  RESUME_VERSION_INVALID_FOR_JOB: '所选定制简历版本不属于当前岗位或尚未生成成功，请刷新后重试。',
  INVALID_WORKSPACE_MODE: '工作台模式开关参数无效，仅支持开启或关闭。',
  WORKSPACE_MODE_STORE_UNAVAILABLE: '工作台模式配置存储未初始化。',
  UNSAFE_EXPORT_PATH: '导出文件路径不在安全目录内，已阻止打开文件夹。',
  RESUME_ARTIFACT_MISSING: '未找到该版本的 PDF 导出文件，请先重新生成或导出简历。',
  JD_TEXT_TOO_SHORT: '粘贴的岗位 JD 内容过短（至少需要 20 个字），请补充完整职责或要求。',
  JD_TEXT_TOO_LONG: '粘贴的岗位 JD 内容超出上限（最多 50000 字），请精简后重试。',
  SOURCE_URL_TOO_LONG: '原帖链接长度不能超过 2000 个字符。',
  INVALID_SOURCE_URL: '原帖链接格式无效，请输入有效的 http:// 或 https:// 网址。',
  UNSUPPORTED_PLATFORM: '暂不支持该平台标识，请留空由系统自动识别。',
  EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE: '检测到相同原帖链接的已有岗位，不支持强制新建重复记录，请选择复用已有岗位或更新详情。',
  TARGET_JOB_MISMATCH: '指定的目标岗位不在当前重复匹配列表中，请刷新后重试。',
  TARGET_JOB_REQUIRED: '当前未匹配到重复岗位，执行复用或更新详情时必须指定有效的目标岗位。',
  TARGET_JOB_NOT_FOUND: '指定的目标岗位不存在，请刷新后重试。',
  PREPARATION_CACHE_CONFLICT: '该岗位的共享职位描述缓存存在冲突，请刷新后重试。',
  CLEANED_JD_INSUFFICIENT: '粘贴的 JD 有效正文内容不足，请粘贴完整的岗位职责或任职要求后再试。',
  REDACTION_RETENTION_FAILED: '粘贴的 JD 脱敏后有效内容不足，请补充完整岗位正文后重试。',
  PRIVACY_REMAINS: '粘贴的 JD 含有未能脱敏的敏感联系方式，请清理后重试。',
  SOURCE_METADATA_DRIFT: '原岗位元数据校验不一致，请核对后重试。',
}

export const SEND_NOTICE_LABELS: Record<string, string> = {
  PRESET_GREETING_USED:
    '已发送（实际发出 BOSS 默认招呼语）：检测到你的 BOSS 直聘开启了「自动打招呼」，本次实际发出的是你在 BOSS 端设置的默认招呼语。如需改为发送工作台生成的定制招呼语，请前往 BOSS 直聘「设置 → 打招呼语」关闭自动打招呼后再试。',
  PRESET_GREETING_WITH_IMAGE_SKIPPED:
    '已发送（实际发出 BOSS 默认招呼语，未发送简历页图）：检测到你的 BOSS 直聘开启了「自动打招呼」，本次直接发出了 BOSS 默认招呼语，因此跳过了简历页图。如需发送定制招呼语和简历页图，请前往 BOSS 直聘「设置 → 打招呼语」关闭自动打招呼后再试。',
  IMAGE_FALLBACK_NO_UPLOAD:
    '已发送定制招呼语（简历页图未发出）：当前 BOSS 聊天页面未开放图片上传入口（可能需待 HR 回复后才允许发图），已自动为您改发定制文字招呼语，请待 HR 回复后再手动发送简历。',
  IMAGE_FALLBACK_FIRST_CONTACT_POPUP:
    '已发送定制招呼语（简历页图未发出）：该岗位弹出首次沟通文字窗口，BOSS 暂不支持在首聊弹窗直接发图，已自动为您改发定制文字招呼语，请待 HR 回复后再手动发送简历。',
}

export const SEND_STEP_STATUS_LABELS: Record<string, string> = {
  pending: '待执行',
  running: '执行中',
  success: '已成功',
  sent: '已成功',
  completed: '已成功',
  failed: '已失败',
  needs_review: '待核对',
  critical: '需人工核对',
  cancelled: '已取消',
  skipped: '已跳过',
  paused: '已暂停',
  interrupted: '已中断',
}

export function scoreLabel(key: string): string {
  return SCORE_LABELS[key] ?? '评分维度'
}

export function scoreLabelWithMax(key: string): string {
  return SCORE_LABELS_WITH_MAX[key] ?? '评分'
}

export function scoreMax(key: string): number | null {
  return Object.prototype.hasOwnProperty.call(SCORE_MAX_VALUES, key)
    ? SCORE_MAX_VALUES[key]
    : null
}

export function formatDateTime(raw?: string | null): string {
  const trimmed = raw?.trim() ?? ''
  if (!trimmed) return ''
  const parsed = new Date(trimmed)
  if (Number.isNaN(parsed.getTime())) return trimmed
  const pad = (value: number) => String(value).padStart(2, '0')
  const year = parsed.getFullYear()
  const month = pad(parsed.getMonth() + 1)
  const day = pad(parsed.getDate())
  const hour = pad(parsed.getHours())
  const minute = pad(parsed.getMinutes())
  const second = pad(parsed.getSeconds())
  return `${year}-${month}-${day} ${hour}:${minute}:${second}`
}

export function formatBenefitText(
  kind: 'work_schedule' | 'social_insurance_housing_fund',
  category: string,
  basis: string,
): string {
  const cleanBasis = basis?.trim() ?? ''
  if (category === 'unknown') {
    if (cleanBasis) return cleanBasis
    return kind === 'work_schedule' ? 'JD未说明工作制度' : 'JD未说明五险一金'
  }
  const map = kind === 'work_schedule' ? WORK_SCHEDULE_LABELS : INSURANCE_LABELS
  const label = map[category] ?? '未说明'
  return cleanBasis ? `${label}（${cleanBasis}）` : label
}

export function isBottomLineTriggered(status: string): boolean {
  return status === 'hit' || status === 'violated'
}

export function formatUnifiedBenefits(
  benefits?: {
    work_schedule?: { category?: string }
    social_insurance_housing_fund?: { category?: string }
  } | null,
): string {
  if (!benefits) return '未说明'
  const parts: string[] = []
  const scheduleCat = benefits.work_schedule?.category ?? 'unknown'
  if (scheduleCat !== 'unknown') {
    const label = WORK_SCHEDULE_LABELS[scheduleCat]
    if (label && label !== '未说明') parts.push(label)
  }
  const insuranceCat = benefits.social_insurance_housing_fund?.category ?? 'unknown'
  if (insuranceCat !== 'unknown') {
    const label = INSURANCE_LABELS[insuranceCat]
    if (label && label !== '未说明') parts.push(label)
  }
  return parts.length ? parts.join(' · ') : '未说明'
}

export function bottomLineStatusLabel(status: string): string {
  return BOTTOM_LINE_STATUS_LABELS[status] ?? '未说明'
}

export function formatBottomLineRule(check: { id?: string; rule?: string }, index: number): string {
  const text = check.rule?.trim()
  return text || `底线规则 #${index + 1}`
}

export function jobAvailabilityLabel(availability: string): string {
  return JOB_AVAILABILITY_LABELS[availability] ?? '未知状态'
}

export function batchStatusLabel(status: string): string {
  return BATCH_STATUS_LABELS[status] ?? '未知状态'
}

export function reviewItemStatusLabel(status: string): string {
  return REVIEW_ITEM_STATUS_LABELS[status] ?? '未知状态'
}

export function bonusStatusLabel(status: string): string {
  return BONUS_STATUS_LABELS[status] ?? '未说明'
}

export function earlyExitTypeLabel(exitType: string): string {
  return EARLY_EXIT_TYPE_LABELS[exitType] ?? '预筛淘汰'
}

export function collectionStatusLabel(status: string): string {
  return COLLECTION_STATUS_LABELS[status] ?? '未知状态'
}

const COLLECTION_STOP_REASONS: Record<string, string> = {
  confirmed_site_end: '平台明确显示结束',
  list_no_progress_end_unknown: '等待内未加载出更多新岗位，已暂停（可点击「继续原任务」重试）',
  batch_limit_end_unknown: '已按本次设定的批次上限采集完成（平台列表可能仍有更多岗位）',
  LIST_QUOTA_REACHED: '列表每日额度用尽，已暂停',
  DETAIL_QUOTA_REACHED: '详情每日额度用尽，已暂停',
  user_paused: '用户停止，已暂停',
  process_restarted: '服务重启导致任务中断，可点击「继续原任务」接着采集',
  consecutive_detail_timeouts: '连续 3 个岗位详情页加载超时，已安全中断（可点击「继续原任务」接着采集）',
  detail_navigate_timeout: '岗位详情页加载超时，已跳过该岗位',
  detail_runtime_exception: '岗位详情页脚本读取异常，已跳过该岗位',
  consecutive_detail_runtime_errors: '连续 3 个岗位详情页脚本异常，已安全中断（可点击「继续原任务」接着采集）',
  boss_search_empty_shell: 'BOSS 搜索页返回空壳页面（可能触发静默限流或页面未渲染），已安全暂停，请稍后重试',
  liepin_login_wall_consecutive: '连续 5 个猎聘岗位触发登录墙，已自动暂停，请确认浏览器登录态后再继续',
  job51_transient_timeout: '前程无忧请求临时超时，已安全中断（可点击「继续原任务」重试）',
  job51_fetch_aborted_timeout: '前程无忧页内请求等待超时已中止，可点击「继续原任务」重试',
  job51_empty_evaluate: '前程无忧页内请求未返回结果，已安全中断（可点击「继续原任务」重试）',
  job51_transient_fetch_error: '前程无忧页内请求发生临时异常，已安全中断（可点击「继续原任务」重试）',
  job51_ui_filter_failed: '前程无忧页面官方筛选项未能生效（可能页面加载较慢或筛选项结构变动），已安全暂停；请确认浏览器页面正常后点击「继续原任务」重试',
  JOB51_RESPONSE_INVALID_JSON: '前程无忧返回数据不是合法 JSON，任务已安全停止',
  JOB51_RESPONSE_INVALID_STRUCTURE: '前程无忧返回数据结构异常，任务已安全停止',
  ZHILIAN_SEARCH_NOT_CONFIRMED: '智联招聘搜索结果未能在等待时间内确认更新，已安全停止',
  ZHILIAN_SEARCH_CONTROLS_MISSING: '未找到智联招聘搜索框或搜索按钮，已安全停止',
  ZHILIAN_SEARCH_SUBMIT_FAILED: '智联招聘搜索提交失败，已安全停止',
  zhilian_split_click_miss: '智联招聘双栏列表未能点中目标岗位卡片，已跳过该岗位',
  zhilian_split_detail_timeout: '智联招聘双栏右侧详情加载超时，已跳过该岗位',
  zhilian_split_context_missing: '智联招聘双栏详情上下文缺失，请重试或切换列表刷新。',
  BOSS_LIST_PARSE_FAILED: 'BOSS 列表页面解析失败，请确认页面正常加载后重试。',
  REAL_PLATFORM_NOT_AUTHORIZED: '真实平台操作尚未授权，已安全阻止。',
  IPC_PROTOCOL_ERROR: '连接器通信协议异常，请重启采集或联系排查。',
  CDP_DISCONNECTED: '与本地 Chrome 调试口连接已断开，请确认专用 Chrome 窗口仍在运行。',
  RISK_COOLDOWN_ACTIVE: '账号风控冷却中，已暂停发起新的采集任务',
  LEGACY_SEARCH_REQUIRES_NEW_TASK: '旧版搜索条件不兼容，请创建新任务',
  safety_captcha: '检测到明确安全验证，采集已停止；请在浏览器中人工处理',
  safety_verification_unconfirmed: '检测到无法确认的安全相关页面请求，已阻断并停止；尚未证实浏览器显示验证码',
  safety_login_required: 'BOSS 直聘登录状态已失效，请重新登录后再采集',
  safety_rate_limit: '触发平台访问频率提醒，已安全停止，请稍后再试',
  safety_account_abnormal: '检测到账号异常提示，已安全停止，请先在浏览器核查账号状态',
  safety_daily_limit: '已触达平台当日访问上限，已安全停止',
  NODE_ENVIRONMENT_INVALID: '未检测到可用的 Node.js 22+ 运行环境，请安装 Node.js 22 或更高版本后重试',
  NODE_VERSION_UNSUPPORTED: '当前本机 Node.js 版本过低（需 22 及以上并支持原生 WebSocket），请升级 Node.js 22+ 后重试',
  NODE_HASH_MISMATCH: '项目内置 Node.js 完整性校验未通过，已安全阻断采集',
  NODE_MANIFEST_INVALID: '项目环境清单中的 Node.js 配置异常，已安全阻断采集',
}

const BOSS_FILTER_FIELDS: Record<string, string> = {
  keyword: '关键词',
  city: '城市',
  jobType: '求职类型',
  salary: '薪资待遇',
  experience: '工作经验',
  degree: '学历要求',
  scale: '公司规模',
}

const BOSS_FILTER_REASONS: Record<string, string> = {
  BOSS_FILTER_MISMATCH: '平台实际选中条件与任务条件不一致',
  BOSS_FILTER_UNVERIFIABLE: '无法核实平台实际选中条件',
}

export const JOB_UNAVAILABLE_REASON_LABELS: Record<string, string> = {
  liepin_login_wall: '猎聘详情页触发登录墙，已跳过该岗位',
  job_closed: '岗位已停招/下架，已跳过',
  empty_jd: '岗位详情内容为空，已跳过',
  cleaned_jd_insufficient: '岗位有效正文不足，已跳过',
}

export function jobUnavailableReasonLabel(reason?: string | null): string {
  const clean = (reason ?? '').trim()
  if (!clean) return ''
  const key = clean.startsWith('job_unavailable:') ? clean.slice('job_unavailable:'.length) : clean
  return Object.prototype.hasOwnProperty.call(JOB_UNAVAILABLE_REASON_LABELS, key)
    ? JOB_UNAVAILABLE_REASON_LABELS[key]
    : clean
}

export function collectionStopReasonLabel(reason?: string | null, platform?: string | null): string {
  const clean = (reason ?? '').trim()
  if (!clean) return '无'
  if (
    (platform === 'liepin' || platform === '51job' || platform === 'zhilian') &&
    clean === 'safety_login_required'
  ) {
    return `${platformLabel(platform)}登录状态已失效，请重新登录后再采集`
  }
  if (clean.startsWith('ZHILIAN_SEARCH_SUBMIT_FAILED:')) {
    return COLLECTION_STOP_REASONS.ZHILIAN_SEARCH_SUBMIT_FAILED
  }
  if (clean.startsWith('detail_filtered:')) {
    const sub = clean.slice('detail_filtered:'.length).trim()
    if (sub && Object.prototype.hasOwnProperty.call(PREFILTER_REASON_LABELS, sub)) {
      return `详情二次过滤（${prefilterReasonLabel(sub)}）`
    }
    return PREFILTER_REASON_LABELS.detail_filtered
  }
  if (clean.startsWith('job_unavailable:')) {
    return jobUnavailableReasonLabel(clean)
  }
  const filterMessages = clean.split('|').map(part => {
    const match = /^(BOSS_FILTER_MISMATCH|BOSS_FILTER_UNVERIFIABLE)(?::([a-zA-Z,]+))?$/.exec(part)
    if (!match) return ''
    const fields = (match[2] || '').split(',').filter(field => Object.hasOwn(BOSS_FILTER_FIELDS, field))
    const details = fields.map(field => BOSS_FILTER_FIELDS[field]).join('、')
    return BOSS_FILTER_REASONS[match[1]] + (details ? `（${details}）` : '')
  })
  if (filterMessages.every(Boolean)) {
    return `${filterMessages.join('，')}，已安全停止`
  }
  const terminalMatch = /^connector_terminal:([A-Z0-9_]+):([a-z_]+):/.exec(clean)
  if (terminalMatch) {
    const [, code, op] = terminalMatch
    if (
      code === 'CDP_ENDPOINT_ERROR' ||
      code === 'CDP_ENDPOINT_TIMEOUT' ||
      code === 'CDP_ENDPOINT_STATUS' ||
      code === 'CDP_WS_TIMEOUT'
    ) {
      return '未连接到专用 Chrome 调试窗口，请先前往「设置 → 连接与模型」按步骤启动专用 Chrome 并完成登录后再开始采集'
    }
    if (code === 'LOOPBACK_CDP_REQUIRED' || code === 'INVALID_WS_ADDRESS') {
      return '本地 Chrome 调试地址配置无效，请前往「设置 → 连接与模型」检查并恢复默认地址后再试'
    }
    if (code === 'CDP_TIMEOUT' && op === 'navigate') {
      return '页面加载超时导致连接中断，可点击「继续原任务」接着采集'
    }
    if (code === 'CDP_DISCONNECTED' || code === 'IPC_EOF') {
      return '浏览器调试连接已断开，请确认专用 Chrome 窗口仍在运行后重试或继续'
    }
    if (code === 'CDP_TIMEOUT' || code === 'IPC_TIMEOUT') {
      return '浏览器响应超时，采集已安全停止'
    }
    if (code === 'TARGET_CLOSED') {
      return '采集标签页已关闭，采集已停止'
    }
    if (code === 'UNAUTHORIZED_NAVIGATION') {
      return '检测到未授权的页面跳转，已安全拦截并停止采集'
    }
  }
  return Object.prototype.hasOwnProperty.call(COLLECTION_STOP_REASONS, clean)
    ? COLLECTION_STOP_REASONS[clean]
    : clean
}

export function prefilterReasonLabel(reason?: string | null): string {
  const clean = (reason ?? '').trim()
  if (!clean) return ''
  return Object.prototype.hasOwnProperty.call(PREFILTER_REASON_LABELS, clean)
    ? PREFILTER_REASON_LABELS[clean]
    : clean
}

export function runtimeModeLabel(mode: string): string {
  return RUNTIME_MODE_LABELS[mode] ?? '未知模式'
}

export function employmentLabel(value: string): string {
  return EMPLOYMENT_LABELS[value] ?? '未说明'
}

export function materialRequestKindLabel(kind: string | undefined): string {
  if (!kind) return '定制材料'
  return MATERIAL_REQUEST_KIND_LABELS[kind] ?? '定制材料'
}

export function materialStatusLabel(status: string | undefined): string {
  if (!status) return '未知状态'
  return MATERIAL_STATUS_LABELS[status] ?? '未知状态'
}

export function autoGreetingStatusLabel(status: string | undefined): string {
  if (!status) return '未知状态'
  return AUTO_GREETING_STATUS_LABELS[status] ?? '未知状态'
}

export function materialErrorLabel(codeOrMessage: string | undefined): string {
  const clean = (codeOrMessage ?? '').trim()
  if (!clean) return ''
  if (Object.prototype.hasOwnProperty.call(MATERIAL_ERROR_LABELS, clean)) {
    return MATERIAL_ERROR_LABELS[clean]
  }
  if (clean.includes(',')) {
    const seen = new Set<string>()
    const mapped: string[] = []
    for (const raw of clean.split(',')) {
      const part = raw.trim()
      if (!part) continue
      const label = Object.prototype.hasOwnProperty.call(MATERIAL_ERROR_LABELS, part)
        ? MATERIAL_ERROR_LABELS[part]
        : part
      if (!seen.has(label)) {
        seen.add(label)
        mapped.push(label)
      }
    }
    return mapped.join('；')
  }
  return clean
}

export function resolveMaterialApiError(error: unknown, fallback: string): string {
  if (error && typeof error === 'object') {
    const maybeCode = (error as { code?: unknown }).code
    if (typeof maybeCode === 'string' && Object.prototype.hasOwnProperty.call(MATERIAL_ERROR_LABELS, maybeCode)) {
      return MATERIAL_ERROR_LABELS[maybeCode]
    }
  }
  if (error instanceof Error) {
    const mapped = materialErrorLabel(error.message)
    if (mapped) return mapped
  }
  return fallback
}

export function sendErrorLabel(code?: string | null): string {
  const clean = (code ?? '').trim()
  if (!clean) return ''
  return Object.prototype.hasOwnProperty.call(SEND_ERROR_LABELS, clean)
    ? SEND_ERROR_LABELS[clean]
    : clean
}

export function isSendNoticeCode(code?: string | null): boolean {
  const clean = (code ?? '').trim()
  return Boolean(clean && Object.prototype.hasOwnProperty.call(SEND_NOTICE_LABELS, clean))
}

export function sendNoticeLabel(code?: string | null): string {
  const clean = (code ?? '').trim()
  if (!clean) return ''
  return Object.prototype.hasOwnProperty.call(SEND_NOTICE_LABELS, clean)
    ? SEND_NOTICE_LABELS[clean]
    : ''
}

export const RISK_COOLDOWN_MODULE_LABELS: Record<string, string> = {
  collection: '岗位采集',
  sending: '投递发送',
  monitoring: '回复监测',
}

export const RISK_COOLDOWN_REASON_LABELS: Record<string, string> = {
  captcha: '验证码/安全验证',
  safety_captcha: '验证码/安全验证',
  verification_unconfirmed: '待确认安全验证',
  safety_verification_unconfirmed: '待确认安全验证',
  rate_limit: '频率限制',
  safety_rate_limit: '频率限制',
  login_required: '登录失效',
  safety_login_required: '登录失效',
  account_abnormal: '账号异常',
  safety_account_abnormal: '账号异常',
  daily_limit: '当日上限',
  safety_daily_limit: '当日上限',
  liepin_login_wall_consecutive: '连续触发登录墙',
  PRESET_GREETING_POPUP_BLOCKED: '自动打招呼弹窗',
}

export function riskCooldownModuleLabel(module?: string | null): string {
  const clean = (module ?? '').trim()
  if (!clean) return '平台交互'
  return Object.prototype.hasOwnProperty.call(RISK_COOLDOWN_MODULE_LABELS, clean)
    ? RISK_COOLDOWN_MODULE_LABELS[clean]
    : clean
}

export function riskCooldownReasonLabel(reason?: string | null, platform?: string | null): string {
  const clean = (reason ?? '').trim()
  if (!clean) return '风控安全信号'
  if (
    (platform === 'liepin' || platform === '51job' || platform === 'zhilian') &&
    (clean === 'login_required' || clean === 'safety_login_required')
  ) {
    return `${platformLabel(platform)}登录失效`
  }
  return Object.prototype.hasOwnProperty.call(RISK_COOLDOWN_REASON_LABELS, clean)
    ? RISK_COOLDOWN_REASON_LABELS[clean]
    : clean
}

export function sendStepStatusLabel(status?: string | null, taskStatus?: string | null): string {
  const clean = (status ?? '').trim()
  if (!clean) return '未知状态'
  if (clean === 'critical' && taskStatus === 'running') {
    return '执行中'
  }
  return Object.prototype.hasOwnProperty.call(SEND_STEP_STATUS_LABELS, clean)
    ? SEND_STEP_STATUS_LABELS[clean]
    : '未知状态'
}

export const PLATFORM_LABELS: Record<string, string> = {
  boss: 'BOSS直聘',
  liepin: '猎聘',
  zhilian: '智联招聘',
  '51job': '前程无忧',
  lagou: '拉勾',
  maimai: '脉脉',
  manual: '手动粘贴',
  other: '其他平台',
}

export function platformLabel(platform?: string | null): string {
  const clean = (platform ?? '').trim().toLowerCase()
  if (!clean) return PLATFORM_LABELS.manual
  return Object.prototype.hasOwnProperty.call(PLATFORM_LABELS, clean)
    ? PLATFORM_LABELS[clean]
    : PLATFORM_LABELS.other
}

const URL_PLATFORM_DOMAINS: Array<[string, string]> = [
  ['zhipin.com', 'boss'],
  ['liepin.com', 'liepin'],
  ['zhaopin.com', 'zhilian'],
  ['51job.com', '51job'],
  ['lagou.com', 'lagou'],
  ['maimai.cn', 'maimai'],
]

export function inferPlatformFromUrl(url?: string | null): string {
  const trimmed = (url ?? '').trim()
  if (!trimmed) return 'manual'
  try {
    const parsed = new URL(trimmed)
    const protocol = parsed.protocol.toLowerCase()
    if ((protocol !== 'http:' && protocol !== 'https:') || !parsed.hostname) {
      return 'manual'
    }
    const host = parsed.hostname.toLowerCase().replace(/\.$/, '')
    for (const [domain, platform] of URL_PLATFORM_DOMAINS) {
      if (host === domain || host.endsWith(`.${domain}`)) {
        return platform
      }
    }
    return 'other'
  } catch {
    return 'manual'
  }
}

export const MANUAL_INGEST_ERROR_LABELS: Record<string, string> = {
  JD_TEXT_TOO_SHORT: '粘贴的岗位 JD 内容过短（至少需要 20 个字），请补充完整职责或要求。',
  JD_TEXT_TOO_LONG: '粘贴的岗位 JD 内容超出上限（最多 50000 字），请精简后重试。',
  SOURCE_URL_TOO_LONG: '原帖链接长度不能超过 2000 个字符。',
  INVALID_SOURCE_URL: '原帖链接格式无效，请输入有效的 http:// 或 https:// 网址。',
  UNSUPPORTED_PLATFORM: '暂不支持该平台标识，请留空由系统自动识别。',
  EXACT_URL_DUPLICATE_CANNOT_FORCE_CREATE: '检测到相同原帖链接的已有岗位，不支持强制新建重复记录，请选择复用已有岗位或更新详情。',
  TARGET_JOB_MISMATCH: '指定的目标岗位不在当前重复匹配列表中，请刷新后重试。',
  TARGET_JOB_REQUIRED: '当前未匹配到重复岗位，执行复用或更新详情时必须指定有效的目标岗位。',
  TARGET_JOB_NOT_FOUND: '指定的目标岗位不存在，请刷新后重试。',
  PREPARATION_CACHE_CONFLICT: '该岗位的共享职位描述缓存存在冲突，请刷新后重试。',
  CLEANED_JD_INSUFFICIENT: '粘贴的 JD 有效正文内容不足，请粘贴完整的岗位职责或任职要求后再试。',
  REDACTION_RETENTION_FAILED: '粘贴的 JD 脱敏后有效内容不足，请补充完整岗位正文后重试。',
  PRIVACY_REMAINS: '粘贴的 JD 含有未能脱敏的敏感联系方式，请清理后重试。',
  SOURCE_METADATA_DRIFT: '原岗位元数据校验不一致，请核对后重试。',
  JOB_CLOSED: '粘贴的 JD 内容显示该岗位已关闭或失效，请核对后重试。',
  RESUME_BINDING_NOT_ALLOWED_FOR_STATUS: '当前跟进状态不支持绑定投递简历版本。',
  RESUME_VERSION_INVALID_FOR_JOB: '所选定制简历版本不属于当前岗位或尚未生成成功，请刷新后重试。',
  INVALID_WORKSPACE_MODE: '工作台模式开关参数无效，仅支持开启或关闭。',
  WORKSPACE_MODE_STORE_UNAVAILABLE: '工作台模式配置存储未初始化。',
  UNSAFE_EXPORT_PATH: '导出文件路径不在安全目录内，已阻止打开文件夹。',
  RESUME_ARTIFACT_MISSING: '未找到该版本的 PDF 导出文件，请先重新生成或导出简历。',
}

export function manualIngestErrorLabel(codeOrMessage?: string | null): string {
  const clean = (codeOrMessage ?? '').trim()
  if (!clean) return ''
  return Object.prototype.hasOwnProperty.call(MANUAL_INGEST_ERROR_LABELS, clean)
    ? MANUAL_INGEST_ERROR_LABELS[clean]
    : clean
}

export function resolveManualIngestError(error: unknown, fallback: string): string {
  if (error && typeof error === 'object') {
    const maybeCode = (error as { code?: unknown }).code
    if (
      typeof maybeCode === 'string' &&
      Object.prototype.hasOwnProperty.call(MANUAL_INGEST_ERROR_LABELS, maybeCode)
    ) {
      return MANUAL_INGEST_ERROR_LABELS[maybeCode]
    }
  }
  if (error instanceof Error) {
    const mapped = manualIngestErrorLabel(error.message)
    if (mapped) return mapped
  }
  return fallback
}
