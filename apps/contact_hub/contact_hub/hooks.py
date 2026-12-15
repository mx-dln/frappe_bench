app_name = "contact_hub"
app_title = "Contact Hub"
app_publisher = "mx-dln"
app_description = "Unified calls, messages, email and visitor chat"
app_email = ""
app_license = "MIT"
required_apps = ["frappe"]
before_install = "contact_hub.install.ensure_roles"
app_include_js = ["/assets/contact_hub/dist/contact-hub.js"]
app_include_css = ["/assets/contact_hub/css/contact-hub.css", "/assets/contact_hub/css/contact-layout.css"]
doctype_js = {"Contact": "public/js/contact.js", "CH Settings": "public/js/settings.js"}
after_install = "contact_hub.install.after_install"
after_migrate = "contact_hub.install.after_migrate"
doc_events = {
    "Communication": {"after_insert": "contact_hub.email.link_incoming"},
    "Email Account": {"before_validate": "contact_hub.email.ensure_inbox"},
}
has_permission = {"CH Recording": "contact_hub.security.recording_permission"}
scheduler_events = {"cron": {"*/5 * * * *": ["contact_hub.jobs.sync_sms_status"]}}
website_route_rules = [{"from_route": "/contact-chat", "to_route": "contact_hub_chat"}]
