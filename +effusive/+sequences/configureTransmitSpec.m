function TransmitSpec = configureTransmitSpec( ...
    numElements, txrxFrameRate, transmitPulseLength, aperturePercentage, ...
    planewaveOpeningAngle, c0 ...
)
% Configure the EchoFrame transmit specification struct.
%
% Parameters
% ----------
% numElements : int
%     Number of transducer elements.
% txrxFrameRate : float
%     Realized TX/RX frame rate [Hz], `1e6 / txrxPeriodUs`.
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% transmitPulseLength : int
%     Transmit pulse length [half cycles].
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% aperturePercentage : float
%     Transmit aperture percentage (0-100).
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% planewaveOpeningAngle : float
%     Total steering angle range for plane waves [degrees].
%
%     !!! danger
%         This parameter affects acoustic safety. Do not change without
%         understanding the acoustic safety implications.
%
% c0 : float
%     Speed of sound [m/s].
%
% Returns
% -------
% TransmitSpec : struct
%     EchoFrame transmit specification.
%
% Raises
% ------
% effusive:sequences:transmitApertureTooSmall
%     If fewer than 2 elements transmit.
arguments
    numElements (1,1) double
    txrxFrameRate (1,1) double
    transmitPulseLength (1,1) double
    aperturePercentage (1,1) double
    planewaveOpeningAngle (1,1) double
    c0 (1,1) double
end
    TransmitSpec = struct( ...
        txrxFrameRate=txrxFrameRate, ...
        transmitPulseLength=transmitPulseLength, ...
        aperturePercentage=aperturePercentage, ...
        planewaveOpeningAngle=planewaveOpeningAngle, ...
        c0=c0, ...
        apodization=effusive.sequences.calculateApertureApodization(numElements, aperturePercentage, 0.1) ...
    );
    % EchoFrame derives its plane-wave delays from the spacing between
    % transmitting elements: with fewer than two they are NaN, every image is NaN,
    % and its clutter filter ends MATLAB.
    if nnz(TransmitSpec.apodization) < 2
        error('effusive:sequences:transmitApertureTooSmall', ...
            ['A %g%% transmit aperture leaves %d of %d elements transmitting; ' ...
             'at least 2 must. Widen the TX aperture.'], ...
            aperturePercentage, nnz(TransmitSpec.apodization), numElements);
    end
end
