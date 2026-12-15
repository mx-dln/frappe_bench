import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def after_install():
    after_migrate()


def ensure_roles():
    for role in ('Communications Agent', 'Communications Manager', 'Recording Supervisor'):
        if not frappe.db.exists('Role', role):
            frappe.get_doc(dict(doctype='Role', role_name=role, desk_access=1)).insert(ignore_permissions=True)


def after_migrate():
    ensure_roles()
    create_custom_fields({'Contact': [
        dict(fieldname='custom_contact_hub_section', fieldtype='Section Break',
             label='Conversations', insert_after='phone_nos'),
        dict(fieldname='custom_contact_hub', fieldtype='HTML', insert_after='custom_contact_hub_section'),
    ]}, update=True)
    for role in ('Communications Agent', 'Communications Manager'):
        if not frappe.db.exists('Custom DocPerm', {'parent':'Contact', 'role':role}):
            frappe.get_doc(dict(doctype='Custom DocPerm', parent='Contact', parenttype='DocType',
                parentfield='permissions', role=role, read=1, write=1, create=1, email=1)).insert(ignore_permissions=True)
    if not frappe.db.get_single_value('CH Settings', 'country_code'):
        frappe.db.set_single_value('CH Settings', 'country_code', '+63')
    frappe.clear_cache(doctype='Contact')
