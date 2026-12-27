# -*- coding: utf-8 -*-
"""
默认配置定义模块

包含 TaskNya 所有配置项的默认值。
"""

# 默认配置
DEFAULT_CONFIG = {
    "monitor": {
        "project_name": "监控任务",
        "check_interval": 60,
        "timeout": None,
        "logprint": 60,

        # 通用任务控制
        "condition_mode": "single",  # single / or / and
        "continuous_mode": False,  # 触发后是否继续监控
        
        # 单文件感知
        "check_file_enabled": False,
        "check_file_path": "/tmp/test_file.txt",
        "check_file_detect_deletion": True,  # 是否检测文件删除
        "check_file_recheck_delay": 60,  # 文件稳定性检测窗口（秒），0=不等待
        "check_file_sample_interval": 30,  # 稳定性检测采样间隔（秒），有效值不超过稳定窗口
        
        # 日志检查
        "check_log_enabled": False,
        "check_log_path": "/tmp/test.log",
        "check_log_markers": ["完成", "done"],
        "check_log_mode": "full",  # 日志检测模式 ("full" 或 "incremental")
        
        # GPU功耗检查
        "check_gpu_power_enabled": False,
        "check_gpu_power_threshold": 50.0,
        "check_gpu_power_gpu_ids": "all",
        "check_gpu_power_consecutive_checks": 3,
        "check_gpu_power_trigger_mode": "below",  # 触发模式: "below" 低于阈值, "above" 高于阈值
        
        # 多文件感知（目录监控）
        "check_directory_enabled": False,
        "check_directory_source": "path",  # path / webdav
        "check_directory_path": "C:\\Users\\",
        "webdav_url": "",
        "webdav_username": "",
        "webdav_password": "",
        "check_directory_include_folders": False,  # 是否检测文件夹变化
        "check_directory_exclude_keywords": ["年报", "测试用素材", "往期周报", "视频模板"],  # 排除路径关键词
        "check_directory_report_path": "",  # 报告路径，None=扫描目录下
        "check_directory_recheck_delay": 60,  # 文件稳定性检测窗口（秒），0=不等待
        "check_directory_sample_interval": 30,  # 稳定性检测采样间隔（秒），有效值不超过稳定窗口
        "check_directory_merge_enabled": False,  # 智能合并开关
        "check_directory_merge_quiet": 150,  # 智能合并静默时长（秒）
        "check_directory_merge_max_wait": 600,  # 智能合并最长等待（秒）
        "check_directory_merge_min_interval": 600,  # 合并推送最小间隔（秒）
        "check_directory_group_by_folder": False,  # 报告按目录分组
        "check_directory_fold_volumes": False,  # 报告按卷折叠
        "check_directory_fold_min": 3,  # 分卷折叠最低文件数（整数，>=2）
        "check_directory_action_keywords": {
            "准备压制视频了哦(๑•̀ㅂ•́)ﻭ✧": ["无字幕"],
            "压制视频已上传(◦˙▽˙◦)": ["x264"],
            "字幕准备就绪ヾ(≧▽≦*)o": ["已校"],
            "视频工程文件已上传(◦˙▽˙◦)": ["已复制"],
            "视频组件已上传o((^▽^))o": ["片头", "片尾"],
            "请注意校对字幕(✿◡‿◡)": ["未校"],
            "音频缩混已上传(๑˃̵ᴗ˂̵)ﻭ": ["缩混"]
        },
        "check_directory_detect_added": True,    # 检测新增
        "check_directory_detect_removed": False,  # 检测删除
        "check_directory_detect_modified": False, # 检测修改（默认关闭，防噪）
        "check_directory_continuous_mode": False,  # 旧字段，与 continuous_mode 保持一致
        
        # HTTP 轮询检测
        "check_http_enabled": False,
        "check_http_url": "",
        "check_http_method": "GET",
        "check_http_headers": {},
        "check_http_body": "",
        "check_http_expected_status": 200,
        "check_http_expected_keywords": [],
        "check_http_timeout": 10,
        
        # API 被动触发
        "check_api_enabled": False,
        "check_api_port": 9870,
        "check_api_auth_token": "",
    },
    
    "webhook": {
        "enabled": False,
        "url": "",
        "title": "测试通知",
        "color": "green",
        "custom_text_enabled": False,
        "custom_text_mode": "template",
        "custom_text": "",
        "include_project_name": True,
        "include_project_name_title": "项目",

        "include_start_time": True,
        "include_start_time_title": "开始",

        "include_end_time": True,
        "include_end_time_title": "结束",

        "include_method": True,
        "include_method_title": "方式",

        "include_duration": True,
        "include_duration_title": "耗时",

        "include_hostname": True,
        "include_hostname_title": "主机",

        "include_gpu_info": False,
        "include_gpu_info_title": "GPU",
        
        # 目录监控报告显示选项
        "include_report_summary": True,    # 显示报告摘要统计
        "include_report_details": True,    # 显示详细文件列表
        "include_report_actions": True,    # 显示建议操作

        "footer": "测试消息"
    },
    
    # 通用 Webhook 配置
    "generic_webhook": {
        "enabled": False,
        "url": "",
        "method": "POST",
        "style": "custom",  # custom / text / markdown
        "include_anime_quote": True,  # 是否显示二次元语录（旧配置缺省时按 body 占位符推断）
        "max_items": 10,
        "report_url": "",
        "headers": {
            "Content-Type": "application/json"
        },
        "body": "{\n  \"content\": \"[${project_name}] ${method}: ${detail}\\n耗时: ${duration}\\n${anime_quote}\"\n}",
        "retry_count": 2,
        "timeout": 10,
    },
    
    # 企业微信 Webhook 配置
    "wecom": {
        "enabled": False,
        "url": "",
        "title": "任务完成通知",
        "footer": "此消息由 TaskNya 发送",
        "msg_type": "markdown",
        "custom_text_enabled": False,
        "custom_text_mode": "template",
        "custom_text": "",
        # 共享 include_* 配置
        "include_project_name": True,
        "include_project_name_title": "项目",
        "include_start_time": True,
        "include_start_time_title": "开始",
        "include_end_time": True,
        "include_end_time_title": "结束",
        "include_method": True,
        "include_method_title": "方式",
        "include_duration": True,
        "include_duration_title": "耗时",
        "include_hostname": True,
        "include_hostname_title": "主机",
        "include_gpu_info": False,
        "include_gpu_info_title": "GPU",
        "include_report_summary": True,
        "include_report_details": True,
        "include_report_actions": True,
    },
    
    "email": {
        "enabled": False,
        "smtp_server": "smtp.qq.com",
        "smtp_port": 465,
        "smtp_user": "",
        "smtp_password": "",
        "sender": "",
        "recipient": "",
        "use_ssl": True,
        "title": "🎉 TaskNya 任务完成通知",
        "footer": "此邮件由 TaskNya 自动发送",
        "custom_text_enabled": False,
        "custom_text_mode": "template",
        "custom_text": "",
        
        # 内容显示选项(与webhook共享MessageBuilder配置)
        "include_project_name": True,
        "include_start_time": True,
        "include_end_time": True,
        "include_method": True,
        "include_duration": True,
        "include_hostname": True,
        "include_gpu_info": False,
        
        # 目录监控报告显示选项
        "include_report_summary": True,    # 显示报告摘要统计
        "include_report_details": True,    # 显示详细文件列表
        "include_report_actions": True,    # 显示建议操作
    }
}

