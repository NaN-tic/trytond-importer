from trytond.model import fields
from trytond.pool import PoolMeta, Pool
from .tools import ImporterModel, Setup
from trytond.exceptions import UserError
from trytond.i18n import gettext
from trytond.tools import grouped_slice
from trytond.transaction import Transaction
from trytond.modules.product import round_price
from datetime import datetime


class ImporterInvoice(ImporterModel):
    'Importer Invoice'
    __name__ = 'importer.invoice'

    invoice_number = fields.Char('Invoice Number')
    reference = fields.Char('Reference')
    invoice_date = fields.Date('Date')
    party_name = fields.Char('Party Name')
    party_code = fields.Char('Party Code')
    product_code = fields.Char('Product Code')
    quantity = fields.Float('Product Quantity')
    unit_price = fields.Numeric('Unit Price')
    discount = fields.Numeric('Discount')
    currency = fields.Char('Currency')
    invoice_type = fields.Char('Invoice Type')
    journal = fields.Char('Journal')
    account_move_number = fields.Char('Account Move number')

    def importer_header(self, importing=True):
        return (self.invoice_number, self.journal)

    @classmethod
    def importer_import(cls, records):
        pool = Pool()
        Invoice = pool.get('account.invoice')
        Line = pool.get('account.invoice.line')
        Party = pool.get('party.party')
        Product = pool.get('product.product')
        Journal = pool.get('account.journal')
        Currency = pool.get('currency.currency')
        Move = pool.get('account.move')
        Period = pool.get('account.period')
        Template = pool.get('product.template')

        force = Setup.get().method == 'invoice_force'

        currencies = {x.name: x for x in Currency.search([])}
        currencies.update({x.symbol: x for x in Currency.search([])})
        with Transaction().set_context(active_test=False):
            products = dict((x.code, x) for x in Product.search([]))
        journals = dict((x.code, x) for x in Journal.search([]))
        invoices_to_save = []
        invoices_to_post = []
        lines_to_save = []
        previous_header = None
        invoice = None
        company = Transaction().context.get('company')

        def create_party(name, code):
            values = Party.default_get(
                    [
                            name for name, field in Party._fields.items()
                            if not field.readonly
                            ], with_rec_name=False)
            party = Party(**values)
            party.name = name or code
            party.code = code
            if 'customer' in party._fields:
                party.customer = True
            party.save()
            return [party]

        for record in records:
            header = record.importer_header()
            if any(header) and header != previous_header:
                previous_header = header
                values = Invoice.default_get(
                    [
                            name for name, field in Invoice._fields.items()
                            if not field.readonly
                            ], with_rec_name=False)
                if invoice:
                    invoice.on_change_lines()
                if invoice and 'payment_type' in Invoice._fields:
                    pay_type = invoice.on_change_with_payment_type()
                    invoice.payment_type = pay_type

                invoice_date = record.invoice_date
                if isinstance(record.invoice_date, datetime):
                    invoice_date = record.invoice_date.date()

                invoices = Invoice.search([('company', '=', company),
                    ('number',  '=', record.invoice_number),
                    ('journal.name', '=', record.journal),
                    ('invoice_date', '=', invoice_date)])
                if invoices:
                    invoice = None
                    continue

                invoice = Invoice(**values)
                invoices_to_save.append(invoice)

                invoice.reference = record.reference
                invoice.number = record.invoice_number
                invoice.invoice_date = invoice_date
                if not record.invoice_type in ('in', 'out'):
                    raise UserError(gettext('importer.msg_invalid_invoice_type',
                            type=record.invoice_type))
                invoice.type = record.invoice_type

                if record.currency and record.currency in currencies.keys():
                    invoice.currency = currencies.get(record.currency)

                if record.party_name:
                    with Transaction().set_context(active_test=False):
                        parties = Party.search(
                            [('name', '=', record.party_name)])
                    if len(parties) != 1:
                        raise UserError(gettext('importer.single_party_error',
                                party=record.party_name))
                    party = parties[0]
                elif record.party_code:
                    with Transaction().set_context(active_test=False):
                        parties = Party.search(
                            [('code', '=', record.party_code)])
                    if len(parties) != 1 and not force:
                        raise UserError(gettext('importer.single_party_error',
                                party=record.party_code))
                    elif not parties and force:
                        parties = create_party(record.party_name or
                            record.party_code, record.party_code)
                    party = parties[0]

                if (force and 'customer' in Party._fields and
                        not party.customer):
                    party.customer = True
                    party.save()

                invoice.party = party
                invoice.on_change_party()
                invoice._update_account()
                invoice.journal = journals.get(record.journal)
                if 'payment_type' in Invoice._fields:
                    invoice.payment_type = None
                    pay_type = invoice.on_change_with_payment_type()
                    invoice.payment_type = pay_type
                invoice.lines = []

                if record.account_move_number:
                    period = Period.search([
                            ('start_date', '<=', record.invoice_date),
                            ('end_date', '>=', record.invoice_date),
                            ('type', '=', 'standard'),
                            ('company', '=', company),
                            ], limit=1)
                    moves = Move.search([
                        ('period.fiscalyear', '=', period[0].fiscalyear.id),
                        ('number', '=', record.account_move_number)])
                    move = None
                    if moves:
                        move = moves[0]
                    if move:
                        invoice.move = move
                        invoices_to_post.append(invoice)

            if not invoice:
                continue

            if record.product_code:
                product = products.get(record.product_code)
                if not product:
                    raise UserError(gettext('importer.single_product_error',
                            product=record.product_code))

                values = Line.default_get(
                    [
                            name for name, field in Line._fields.items()
                            if not field.readonly
                            ], with_rec_name=False)
                line = Line(**values)
                line.invoice = invoice
                if (force and invoice.type == 'out'):
                    if not product.salable:
                        product.active = True
                        product.salable = True
                        product.save()
                    if ('validated' in Template._fields and
                            not product.template.validated):
                        template = product.template
                        template.active = True
                        template.validated = True
                        template.save()
                line.product = product
                line.on_change_product()
                if 'product_package' in Line._fields:
                    line.product_package = None
                    line.package_quantity = None
                line.account.company.party.name
                unit_price = record.unit_price or 0
                line.unit_price = round_price(unit_price)
                line.quantity = record.quantity
                if hasattr(Line, 'on_change_quantity'):
                    line.on_change_quantity()
                line.on_change_account()
                line.amount = line.on_change_with_amount()
                lines_to_save.append(line)
                invoice.lines += (line,)

        if invoice:
            invoice.on_change_lines()
            if 'payment_type' in Invoice._fields:
                invoice.payment_type = invoice.on_change_with_payment_type()
        for to_save in grouped_slice(invoices_to_save, count=1000):
            Invoice.save(list(to_save))

        Invoice.post_batch(invoices_to_post)
        return invoices_to_save


class Importer(metaclass=PoolMeta):
    __name__ = 'importer'

    @classmethod
    def _get_methods(cls):
        methods = super()._get_methods()
        methods.update({
                'invoice': {
                    'string': 'Invoice',
                    'model': 'importer.invoice',
                    },
                'invoice_force': {
                    'string': 'Invoice Create/Fix Party and Products',
                    'model': 'importer.invoice',
                    },
                })
        return methods
