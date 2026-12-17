"""Isolated fourth switch for the matched-Cd educational comparison. No production defaults change."""
from tools.rail_factorial import compatibility as three, CODES
from tools.rail_coefficients import require

N_CELLS = tuple(bits+'1' for bits in CODES)
SPLIT = ('0000-J','1000+J','0111-J','1111+J')


def variant(cell, multiplier):
    """DFMN, with optional -J (remove original jet) or +J (restore original jet).
    Always use the existing application moment arm. D,F,M keep the earlier definitions.
    """
    bits, suffix = cell[:4], cell[4:]
    require(bits[:3] in CODES and len(bits)==4 and bits[3] in '01',cell)
    require(suffix in ('', '+J' if bits[0]=='1' else '-J'),cell)
    parent = three(bits[:3],multiplier)
    if bits[3]=='0' and not suffix:
        return parent

    class Study(parent):
        def __init__(self,p,*args):
            original_jet=p['attitude']['jet_damping_factor']
            super().__init__(p,*args)
            require(self.mode=='B' and self.angular and self.angular.variant=='both'
                    and self.angular.force>0 and p['body']['drag_model']=='constant',cell)
            if bits[3]=='1':
                # In AngularLoads.nose_sine the non-fin part includes every other component.
                # This equivalence holds only for the two-component fixtures in this grid.
                parts=self.aero.components
                require(p['body']['transition_length_m']==0. and len(parts)==2 and
                        parts[0][0]==2. and parts[1]==(self.angular.fin,self.angular.fin_x),
                        cell,'nose and fins only')
                self.angular.variant='nose_sine'
            if suffix:
                use_jet=original_jet if suffix=='+J' else 0.
                self.p=dict(self.p,attitude=dict(self.p['attitude'],jet_damping_factor=use_jet))
    return Study

