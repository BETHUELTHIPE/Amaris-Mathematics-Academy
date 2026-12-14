import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('school_portal', '0003_protect_private_school_data'),
    ]

    operations = [
        migrations.AddField(
            model_name='learnerenrollment',
            name='adult_consent_version',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.CreateModel(
            name='LearnerSetupInvite',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('token_digest', models.CharField(editable=False, max_length=64, unique=True)),
                ('recipient_digest', models.CharField(editable=False, max_length=64)),
                ('expires_at', models.DateTimeField()),
                ('consumed_at', models.DateTimeField(blank=True, null=True)),
                ('revoked_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('delivery', models.CharField(choices=[('PREPARING', 'Sending or uncertain'), ('SENT', 'Sent'), ('FAILED', 'Not sent')], default='PREPARING', max_length=10)),
                ('learner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='setup_invites', to='school_portal.learnerenrollment')),
            ],
            options={
                'indexes': [models.Index(fields=['learner', '-created_at'], name='school_port_learner_12a40c_idx')],
            },
        ),
        migrations.CreateModel(
            name='SchoolInvoiceSeat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('invoice', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='seats', to='school_portal.schoolinvoice')),
                ('learner', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='invoice_seats', to='school_portal.learnerenrollment')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('invoice', 'learner'), name='school_invoice_unique_seat')],
            },
        ),
    ]
