# This file is part of the importer module. The COPYRIGHT file at the top
# level of this repository contains the full copyright notices and license terms.
from datetime import timedelta

from trytond.i18n import gettext
from trytond.model import fields
from trytond.pool import Pool, PoolMeta

from .tools import Cache, ImporterModel, Setup


class ImporterRouting(ImporterModel):
    'Importer Production Routing'
    __name__ = 'importer.production.routing'

    name = fields.Char('Routing Name')
    sequence = fields.Integer('Sequence')
    operation = fields.Char('Operation')

    @classmethod
    def importer_start(cls):
        super().importer_start()
        cache = Setup.get().cache
        cache.routings = Cache('production.routing', 'name',
            case_sensitive=True, duplicates='all', required=False)
        cache.operations = Cache('production.routing.operation', 'name',
            duplicates='all')

    def importer_header(self, importing=True):
        return (self.name,)

    def _new_routing(self):
        pool = Pool()
        Routing = pool.get('production.routing')
        return Routing(name=self.name)

    def _get_step(self, routing):
        pool = Pool()
        Step = pool.get('production.routing.step')

        operations = Setup.get().cache.operations[self.operation]
        if not operations:
            return
        category = getattr(self, 'work_center_category', None)
        if category:
            operations = self._filter_operations(operations)
        if len(operations) != 1:
            self.importer_error(gettext('importer.msg_routing_operation',
                    operation=self.operation, category=category or ''))
            return
        operation, = operations
        step = Step(routing=routing, operation=operation)
        self.importer_assign(step)
        return step

    @classmethod
    def importer_import(cls, records):
        setup = Setup.get()
        cache = setup.cache
        routings = []
        steps = []
        header = None
        for record in records:
            setup.current_record = record
            if record.name or header is None:
                header = record
            matches = cache.routings.get(header.name)
            if matches and len(matches) > 1:
                record.importer_error(gettext('importer.msg_routing_duplicate',
                        name=header.name))
                continue
            if matches:
                routing, = matches
            else:
                routing = header._new_routing()
                if not routing:
                    continue
            step = record._get_step(routing)
            if not step:
                continue
            if not matches:
                cache.routings[header.name] = routing
                routings.append((routing, header))
            steps.append((step, record))
        cls.importer_save(routings)
        cls.importer_save([(step, record) for step, record in steps
                if step.routing.id is not None])
        return [routing for routing, _ in routings if routing.id is not None]


class ImporterRoutingWorkDepends(metaclass=PoolMeta):
    __name__ = 'importer.production.routing'

    work_center_category = fields.Char('Work Center Category')

    def _filter_operations(self, operations):
        return [op for op in operations if op.work_center_category
            and op.work_center_category.name == self.work_center_category]


class ImporterRoutingPlanDepends(metaclass=PoolMeta):
    __name__ = 'importer.production.routing'

    time_ = fields.Numeric('Time (minutes)')
    calculation = fields.Char('Calculation', help='standard/fixed')

    def _get_step(self, routing):
        step = super()._get_step(routing)
        if step:
            step.calculation = self.calculation or 'standard'
            step.time = timedelta(minutes=float(self.time_ or 0))
        return step


class Importer(metaclass=PoolMeta):
    __name__ = 'importer'

    @classmethod
    def _get_methods(cls):
        methods = super()._get_methods()
        methods['routings'] = {
            'string': 'Production Routings',
            'model': 'importer.production.routing',
            }
        return methods
