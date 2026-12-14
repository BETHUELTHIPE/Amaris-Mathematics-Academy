import django.core.validators
import django.db.models.deletion
import django.db.models.functions.text
import uuid
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='GradeLevel',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('school_type', models.CharField(choices=[('CAPS', 'CAPS'), ('IEB', 'IEB'), ('TVET', 'TVET'), ('CET', 'CET')], max_length=4)),
                ('code', models.CharField(max_length=24)),
                ('label', models.CharField(max_length=80)),
                ('sort_order', models.PositiveSmallIntegerField()),
                ('active', models.BooleanField(default=True)),
            ],
            options={
                'ordering': ('school_type', 'sort_order', 'code'),
                'constraints': [models.UniqueConstraint(fields=('school_type', 'code'), name='grade_unique_school_type_code'), models.UniqueConstraint(django.db.models.functions.text.Lower('label'), models.F('school_type'), name='grade_unique_school_type_label')],
            },
        ),
        migrations.CreateModel(
            name='Pricing',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('school_type', models.CharField(choices=[('CAPS', 'CAPS'), ('IEB', 'IEB'), ('TVET', 'TVET'), ('CET', 'CET')], max_length=4, unique=True)),
                ('monthly_per_learner', models.DecimalField(decimal_places=2, default=Decimal('450.00'), max_digits=10)),
                ('months', models.PositiveSmallIntegerField(default=12)),
                ('active', models.BooleanField(default=True)),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('monthly_per_learner__gt', 0), ('months__gte', 1), ('months__lte', 60)), name='school_pricing_positive')],
            },
        ),
        migrations.CreateModel(
            name='School',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=180)),
                ('emis', models.CharField(max_length=16, unique=True, validators=[django.core.validators.RegexValidator('^[0-9]{5,16}$', "Enter the school's numeric registration identifier.")])),
                ('province', models.CharField(choices=[('EC', 'Eastern Cape'), ('FS', 'Free State'), ('GP', 'Gauteng'), ('KZN', 'KwaZulu-Natal'), ('LP', 'Limpopo'), ('MP', 'Mpumalanga'), ('NC', 'Northern Cape'), ('NW', 'North West'), ('WC', 'Western Cape')], max_length=3)),
                ('school_type', models.CharField(choices=[('CAPS', 'CAPS'), ('IEB', 'IEB'), ('TVET', 'TVET'), ('CET', 'CET')], max_length=4)),
                ('address', models.TextField(max_length=600)),
                ('admin_name', models.CharField(max_length=160)),
                ('admin_email', models.EmailField(max_length=254)),
                ('admin_cell', models.CharField(max_length=12, validators=[django.core.validators.RegexValidator('^\\+27[1-9][0-9]{8}$', 'Enter a South African cell number.')])),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('province__in', ['EC', 'FS', 'GP', 'KZN', 'LP', 'MP', 'NC', 'NW', 'WC'])), name='schools_valid_province'), models.CheckConstraint(condition=models.Q(('school_type__in', ['CAPS', 'IEB', 'TVET', 'CET'])), name='schools_valid_type')],
            },
        ),
        migrations.CreateModel(
            name='SchoolInvoice',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('learner_count', models.PositiveIntegerField()),
                ('months', models.PositiveSmallIntegerField()),
                ('unit_price', models.DecimalField(decimal_places=2, max_digits=10)),
                ('total', models.DecimalField(decimal_places=2, max_digits=15)),
                ('currency', models.CharField(default='ZAR', max_length=3)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('paid_at', models.DateTimeField(blank=True, null=True)),
                ('coverage_until', models.DateTimeField(blank=True, null=True)),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='invoices', to='school_portal.school')),
                ('sponsor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='sponsored_school_invoices', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='SchoolMember',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(max_length=254)),
                ('verified_at', models.DateTimeField(blank=True, null=True)),
                ('active', models.BooleanField(default=True)),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='members', to='school_portal.school')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='Settlement',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('method', models.CharField(choices=[('PAYFAST', 'PayFast'), ('EFT', 'Manual EFT'), ('PO', 'Purchase order')], max_length=8)),
                ('external_reference', models.CharField(max_length=120)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('invoice', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='settlement', to='school_portal.schoolinvoice')),
                ('recorded_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='UploadJob',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('on_behalf', models.BooleanField(default=False)),
                ('original_filename', models.CharField(max_length=255)),
                ('status', models.CharField(choices=[('PROCESSING', 'Processing'), ('PREVIEW', 'Ready to confirm'), ('QUEUED', 'Confirmed'), ('SUCCEEDED', 'Succeeded'), ('FAILED', 'Failed')], default='PROCESSING', max_length=12)),
                ('original_key', models.CharField(blank=True, max_length=255)),
                ('converted_key', models.CharField(blank=True, max_length=255)),
                ('sha256', models.CharField(max_length=64)),
                ('converted_sha256', models.CharField(blank=True, max_length=64)),
                ('total_rows', models.PositiveIntegerField(default=0)),
                ('created_count', models.PositiveIntegerField(default=0)),
                ('rejected_count', models.PositiveIntegerField(default=0)),
                ('errors', models.JSONField(blank=True, default=list)),
                ('consent_version', models.CharField(max_length=40)),
                ('consent_at', models.DateTimeField()),
                ('confirmed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('finished_at', models.DateTimeField(blank=True, null=True)),
                ('confirmed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='confirmed_school_uploads', to=settings.AUTH_USER_MODEL)),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='uploads', to='school_portal.school')),
                ('uploaded_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='school_uploads', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at',),
            },
        ),
        migrations.CreateModel(
            name='NotificationLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('audience', models.CharField(max_length=16)),
                ('address', models.EmailField(max_length=254)),
                ('status', models.CharField(choices=[('QUEUED', 'Queued'), ('SENDING', 'Sending'), ('SENT', 'Sent'), ('FAILED', 'Failed')], max_length=7)),
                ('attempted_at', models.DateTimeField(auto_now_add=True)),
                ('job', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='notifications', to='school_portal.uploadjob')),
            ],
        ),
        migrations.CreateModel(
            name='LearnerEnrollment',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('first_name', models.CharField(max_length=100)),
                ('last_name', models.CharField(max_length=100)),
                ('date_of_birth', models.DateField()),
                ('learner_email', models.EmailField(blank=True, max_length=254, null=True)),
                ('learner_cell', models.CharField(blank=True, max_length=12, validators=[django.core.validators.RegexValidator('^\\+27[1-9][0-9]{8}$', 'Enter a South African cell number.')])),
                ('parent_name', models.CharField(blank=True, max_length=160)),
                ('parent_email', models.EmailField(blank=True, max_length=254)),
                ('parent_cell', models.CharField(blank=True, max_length=12, validators=[django.core.validators.RegexValidator('^\\+27[1-9][0-9]{8}$', 'Enter a South African cell number.')])),
                ('minor_on_upload', models.BooleanField()),
                ('adult_consent_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('account', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='school_enrollment', to=settings.AUTH_USER_MODEL)),
                ('grade', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='school_portal.gradelevel')),
                ('school', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='enrollments', to='school_portal.school')),
                ('upload', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='school_portal.uploadjob')),
            ],
        ),
        migrations.AddConstraint(
            model_name='schoolinvoice',
            constraint=models.CheckConstraint(condition=models.Q(('currency', 'ZAR'), ('learner_count__gte', 1), ('months__gte', 1), ('total__gt', 0), ('unit_price__gt', 0)), name='school_invoice_positive_zar'),
        ),
        migrations.AddConstraint(
            model_name='schoolmember',
            constraint=models.UniqueConstraint(fields=('school', 'user'), name='school_member_unique'),
        ),
        migrations.AddConstraint(
            model_name='settlement',
            constraint=models.UniqueConstraint(fields=('method', 'external_reference'), name='school_settlement_unique_reference'),
        ),
        migrations.AddIndex(
            model_name='uploadjob',
            index=models.Index(fields=['school', 'status', '-created_at'], name='school_port_school__22acdc_idx'),
        ),
        migrations.AddConstraint(
            model_name='learnerenrollment',
            constraint=models.UniqueConstraint(django.db.models.functions.text.Lower('learner_email'), condition=models.Q(('learner_email__isnull', False)), name='school_learner_unique_email'),
        ),
        migrations.AddConstraint(
            model_name='learnerenrollment',
            constraint=models.UniqueConstraint(django.db.models.functions.text.Lower('first_name'), django.db.models.functions.text.Lower('last_name'), models.F('date_of_birth'), models.F('school'), name='school_learner_unique_identity'),
        ),
    ]
